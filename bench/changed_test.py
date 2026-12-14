"""Sealed second test: "the label in force" on the FDA's own Recent Major Changes (2026 openFDA labels).

Questions are generated mechanically from each label's official RECENT MAJOR CHANGES list (section,
month, added/removed), so no one wrote or tuned them. Gold is (label version, section), never a phrase.

  python bench/changed_test.py build     # writes bench/sealed/changes_2026.jsonl + its sha256 (run ONCE, before any scoring)
  python bench/changed_test.py score     # free retrieval scoring; refuses to run if the file's hash changed

Three kinds per (label, changed section):
  current : "According to the current <drug> label, what does <Section> say about <what>?"  gold = newest version
  as_of   : "What did <Section> of the <drug> label say on <date>?"                         gold = version in force then
  change  : "What changed in <Section> of the <drug> label, and when?"                     gold = BOTH versions
Systems, all within one drug's label, same passages, same hybrid ranker, top 6:
  rag_stale  : index of the benchmark snapshot only (a RAG built once, never re-indexed)
  rag_mixed  : both versions in one index, no dates (a RAG that re-ingests without replacing)
  rag_filter : the version in force on the question's date (strong RAG + date filter: needs version metadata)
  graph      : LabelProof engine (HAS_LABEL version chosen by date; CHANGED edges pick both versions for "change")
"""
import hashlib, json, re, sys, time
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from labelproof import labels  # noqa: E402

SEALED = HERE / "sealed" / "changes_2026.jsonl"
HASHF = HERE / "sealed" / "SEALED.txt"
K = 6


def clean_what(what, secname):
    w = re.sub(r"(?i)recent major changes", "", what)
    w = re.sub(re.escape(secname), "", w, flags=re.I).strip(" ,.-")
    return w if len(w) >= 4 and not re.fullmatch(r"(?i)[a-z]{1,3}", w) else ""


def build():
    if SEALED.exists():
        sys.exit("already sealed; delete by hand only if you mean to re-seal (and say so in the README)")
    V = labels.load(set(json.load(open(labels.CHANGED))))
    qs, seen = [], set()
    for sid in sorted(V):
        vs = V[sid]
        if len(vs) < 2 or not vs[1].recent_changes:
            continue
        v1, v2 = vs
        for rc in vs[1].recent_changes:
            for sec in dict.fromkeys(rc["sections"]):
                if (sid, sec) in seen or sec not in v1.sections or sec not in v2.sections:
                    continue
                seen.add((sid, sec))
                name = labels.SECTION_NAMES.get(sec, "Other")
                what = clean_what(rc["what"], name)
                about = f" about {what.lower()}" if what else ""
                d1 = v1.effective.isoformat()
                base = {"set_id": sid, "drug": v1.drug_name, "section": sec, "change_date": rc["date"],
                        "removed": rc["removed"], "v_old": v1.vid, "v_new": v2.vid}
                qs.append({**base, "kind": "current", "as_of": None, "gold": [v2.vid],
                           "question": f"According to the current {v1.drug_name} label, what does the {name} section say{about}?"})
                qs.append({**base, "kind": "as_of", "as_of": d1, "gold": [v1.vid],
                           "question": f"What did the {name} section of the {v1.drug_name} label say{about} on {d1}?"})
                qs.append({**base, "kind": "change", "as_of": None, "gold": [v1.vid, v2.vid],
                           "question": f"What changed in the {name} section of the {v1.drug_name} label{about}, and when?"})
    for i, q in enumerate(qs):
        q["qid"] = f"chg{i:04d}"
    SEALED.parent.mkdir(exist_ok=True)
    body = "".join(json.dumps(q, sort_keys=True) + "\n" for q in qs)
    SEALED.write_text(body, encoding="utf-8")
    h = hashlib.sha256(body.encode()).hexdigest()
    HASHF.write_text(f"{h}  changes_2026.jsonl\nsealed {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} "
                     f"before any system was scored on it; {len(qs)} questions, "
                     f"{len({q['set_id'] for q in qs})} labels, {len(seen)} changed sections\n")
    print(len(qs), "questions sealed:", h)


def load_sealed():
    body = SEALED.read_text(encoding="utf-8")
    want = HASHF.read_text().split()[0]
    if hashlib.sha256(body.encode()).hexdigest() != want:
        sys.exit("sealed file changed since sealing: refusing to score")
    return [json.loads(l) for l in body.splitlines()]


def score():
    from labelproof import graph as G
    from labelproof.engine import Engine
    from labelproof.hybrid import Hybrid
    qs = load_sealed()
    V = labels.load(set(json.load(open(labels.CHANGED))))
    H = Hybrid()
    vers = {v.vid: v for vs in V.values() for v in vs}
    # passage -> {(version, section)}; a passage identical in both versions counts for both
    tag = {}
    for v in vers.values():
        for sec, cs in v.sections.items():
            for c in cs:
                tag.setdefault(c, set()).add((v.vid, sec))

    def chunks(v):
        return [c for s in sorted(v.sections, key=int) for c in v.sections[s]]

    def top(key, texts, q, k=K):
        s = H.scores(key, texts, q)
        return [texts[i] for i in sorted(range(len(texts)), key=lambda i: -s[i])[:k]]

    graphs = G.open_graphs()
    eng = Engine(graphs, [json.loads(l)["label_raw"] for l in open(labels.FDARX, encoding="utf-8")], llm=None, ontology=G.open_ontology(), versions=V, hybrid=H)
    from labelproof.engine import changes_for
    res = {a: [] for a in ("rag_stale", "rag_mixed", "rag_filter", "graph")}
    for q in qs:
        v1, v2 = vers[q["v_old"]], vers[q["v_new"]]
        when = q["as_of"]
        inforce = v1 if (when and when < v2.effective.isoformat()) else v2
        out = {}
        out["rag_stale"] = top(v1.vid, chunks(v1), q["question"])
        out["rag_mixed"] = top(v1.vid + "+" + v2.vid, chunks(v1) + chunks(v2), q["question"])
        out["rag_filter"] = top(inforce.vid, chunks(inforce), q["question"])
        t0 = time.perf_counter()
        drug = eng.drug(q["question"], q["drug"])
        if q["kind"] == "change":
            # the graph's CHANGED edges say which versions changed this section: read the section in each
            hist = changes_for(eng, drug) if drug else []
            dates = [h["effective"] for h in hist if h["effective"]]
            ctx = []
            for d in dates[-2:]:
                r = eng.ask(q["question"], drug_hint=q["drug"], as_of=d, answer=False)
                ctx += r.get("context", [])[: K // 2]
            out["graph"] = ctx
        else:
            r = eng.ask(q["question"], drug_hint=q["drug"], as_of=when, answer=False)
            out["graph"] = r.get("context", [])
        lat = time.perf_counter() - t0
        for a, ps in out.items():
            gold, sec = set(q["gold"]), q["section"]
            vs_of = [{v for v, _ in tag.get(p, set())} for p in ps]
            stale = sum(1 for vv in vs_of if vv and not (vv & gold))
            hits = {g for g in gold if any((g, sec) in tag.get(p, set()) for p in ps)}
            res[a].append({"qid": q["qid"], "kind": q["kind"], "ok": hits == gold and stale == 0,
                           "sec_hit": hits == gold, "stale": stale, "n": len(ps),
                           **({"latency_s": round(lat, 3)} if a == "graph" else {})})
    outd = HERE / "runs" / "changes-2026"
    outd.mkdir(parents=True, exist_ok=True)
    lines = [f"Sealed label-change test: {len(qs)} questions ({HASHF.read_text().split()[0][:12]}), top {K}",
             "ok = the right version's changed section was retrieved AND no passage came from a version not in force",
             f"{'system':<11} {'all':>6} {'current':>8} {'as_of':>6} {'change':>7} {'stale passages':>15}"]
    for a, rows in res.items():
        json.dump(rows, open(outd / f"{a}.json", "w"))
        pc = lambda k=None: 100 * sum(r["ok"] for r in rows if not k or r["kind"] == k) / max(1, sum(1 for r in rows if not k or r["kind"] == k))
        st = 100 * sum(r["stale"] for r in rows) / max(1, sum(r["n"] for r in rows))
        lines.append(f"{a:<11} {pc():6.1f} {pc('current'):8.1f} {pc('as_of'):6.1f} {pc('change'):7.1f} {st:14.1f}%")
    txt = "\n".join(lines)
    (outd / "score.txt").write_text(txt + "\n")
    print(txt)


if __name__ == "__main__":
    {"build": build, "score": score}[sys.argv[1]]()
