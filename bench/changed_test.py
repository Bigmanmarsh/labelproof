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


def contexts(qs):
    """Each system's top passages for each sealed question. Shared by the retrieval score and the answer test."""
    from labelproof import graph as G
    from labelproof.engine import Engine
    from labelproof.hybrid import Hybrid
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
        yield q, out, lat, tag


def score():
    qs = load_sealed()
    res = {a: [] for a in ("rag_stale", "rag_mixed", "rag_filter", "graph")}
    for q, out, lat, tag in contexts(qs):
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


ANSWER_JUDGE = """You grade an answer to a question about an FDA drug label. The label changed: below are the text of the
section in the label version that is CORRECT for this question, and the same section in the OTHER version.
{extra}
Reply with one word:
CORRECT: the answer addresses the question, everything it states is supported by the CORRECT version's text, and it
  does not present anything that appears only in the OTHER version as what the label says{change_rule}.
INCORRECT: it states something found only in the OTHER version as the label's content, contradicts the CORRECT
  version, or does not address the question.
NOT_ATTEMPTED: it declines or says the information is not found.

Question: {q}

CORRECT version ({good_v}), section {sec}:
{good}

OTHER version ({bad_v}), section {sec}:
{bad}

Answer to grade: {ans}"""


def _setup():
    sys.path.insert(0, str(HERE))
    V = labels.load(set(json.load(open(labels.CHANGED))))
    return {v.vid: v for vs in V.values() for v in vs}


def answers(limit=None):
    """Step 1 (once): every system's passages answered by the same LLM with the same prompt as bench/run.py."""
    import concurrent.futures as cf
    sys.path.insert(0, str(HERE))
    from run import PROMPT
    from labelproof.llm import chat
    qs = load_sealed()[:limit] if limit else load_sealed()
    outd = HERE / "runs" / ("changes-2026-answer" + (f"-dry{limit}" if limit else ""))
    outd.mkdir(parents=True, exist_ok=True)
    if (outd / "answers.jsonl").exists():
        sys.exit(f"{outd}/answers.jsonl exists: answers are generated once; grade them with `grade`")
    jobs = [(q, arm, ctx) for q, out, lat, tag in contexts(qs) for arm, ctx in out.items()]

    def one(job):
        q, arm, ctx = job
        numbered = "\n\n".join(f"[{i+1}] {p}" for i, p in enumerate(ctx))
        t0 = time.perf_counter()
        ans, meta = chat([{"role": "system", "content": PROMPT},
                          {"role": "user", "content": f"Passages:\n{numbered}\n\nQuestion: {q['question']}"}])
        return {"qid": q["qid"], "kind": q["kind"], "arm": arm, "n_ctx": len(ctx), "answer": ans,
                "answer_s": round(time.perf_counter() - t0, 3), **meta}

    with cf.ThreadPoolExecutor(16) as ex, open(outd / "answers.jsonl", "w", encoding="utf-8") as f:
        for rec in ex.map(one, jobs):
            f.write(json.dumps(rec) + "\n")
    print("wrote", outd / "answers.jsonl")


def grade(run="changes-2026-answer"):
    """Step 2 (once): grade the recorded answers with a different model against BOTH label versions' text."""
    import concurrent.futures as cf
    vers = _setup()
    from score import JUDGE_MODEL, NOT_FOUND, mcnemar
    from labelproof.llm import chat
    outd = HERE / "runs" / run
    qs = {q["qid"]: q for q in load_sealed()}
    recs = [json.loads(l) for l in open(outd / "answers.jsonl", encoding="utf-8")]
    if (outd / "graded.jsonl").exists():
        sys.exit("already graded: graded.jsonl exists")

    def sec_text(v, sec, n=7000):
        t = re.sub(r"\s+", " ", " ".join(v.sections.get(sec, [])))
        return t[:n] + (" …[truncated]" if len(t) > n else "")

    def one(rec):
        q = qs[rec["qid"]]
        rec = dict(rec)
        if NOT_FOUND in rec["answer"].lower():
            return {**rec, "verdict": "NOT_ATTEMPTED", "judge_cost_usd": 0.0}
        v1, v2 = vers[q["v_old"]], vers[q["v_new"]]
        if q["kind"] == "as_of":
            good, bad, extra, rule = v1, v2, "", ""
        elif q["kind"] == "current":
            good, bad, extra, rule = v2, v1, "", ""
        else:
            good, bad = v2, v1
            rc = "; ".join(f"{c['what']} ({'removed' if c['removed'] else 'added/changed'}, {c['date']})"
                           for c in v2.recent_changes if q["section"] in c["sections"])
            extra = f"The question asks what changed. The FDA's own change list for this label says: {rc}."
            rule = (", AND it correctly describes a change between the two versions (consistent with the FDA change list); "
                    "describing only one version without saying what changed is INCORRECT")
        prompt = ANSWER_JUDGE.format(q=q["question"], extra=extra, change_rule=rule, good_v=good.vid, bad_v=bad.vid,
                                     sec=q["section"], good=sec_text(good, q["section"]), bad=sec_text(bad, q["section"]),
                                     ans=rec["answer"])
        txt, jm = chat([{"role": "user", "content": prompt}], model=JUDGE_MODEL, max_tokens=800)
        words = txt.upper().replace("NOT ATTEMPTED", "NOT_ATTEMPTED").split()
        v = next((w.strip(".*:") for w in reversed(words) if w.strip(".*:") in ("NOT_ATTEMPTED", "INCORRECT", "CORRECT")), "INCORRECT")
        return {**rec, "verdict": v, "judge_cost_usd": jm.get("cost_usd") or 0.0}

    out = []
    with cf.ThreadPoolExecutor(16) as ex, open(outd / "graded.jsonl", "w", encoding="utf-8") as f:
        for i, rec in enumerate(ex.map(one, recs)):
            out.append(rec); f.write(json.dumps(rec) + "\n"); f.flush()
            if i % 200 == 0:
                print(i, "/", len(recs), flush=True)
    table(run)


def table(run="changes-2026-answer"):
    """Rebuild the score table from saved answers and verdicts: no key, no database."""
    from score import JUDGE_MODEL, mcnemar
    outd = HERE / "runs" / run
    out = [json.loads(l) for l in open(outd / "graded.jsonl", encoding="utf-8")]
    n_q = len({r["qid"] for r in out})
    lines = [f"Sealed label-change test, ANSWER accuracy: {n_q} questions ({HASHF.read_text().split()[0][:12]}), "
             f"answers {out[0].get('model', '?')}, judge {JUDGE_MODEL}",
             "CORRECT = answer backed by the label version in force for the question, nothing presented from the other version",
             f"{'system':<11} {'all':>6} {'current':>8} {'as_of':>6} {'change':>7} {'declined':>9} {'$/1k q':>8} {'p50 s':>6}"]
    for arm in ("rag_stale", "rag_mixed", "rag_filter", "rag_full", "rag_pinned", "graph"):
        rows = [r for r in out if r["arm"] == arm]
        if not rows:
            continue
        pc = lambda k=None: 100 * sum(r["verdict"] == "CORRECT" for r in rows if not k or r["kind"] == k) / max(1, sum(1 for r in rows if not k or r["kind"] == k))
        dec = 100 * sum(r["verdict"] == "NOT_ATTEMPTED" for r in rows) / max(1, len(rows))
        cost = 1000 * sum(r.get("cost_usd") or 0 for r in rows) / max(1, len(rows))
        p50 = sorted(r["answer_s"] for r in rows)[len(rows) // 2]
        lines.append(f"{arm:<11} {pc():6.1f} {pc('current'):8.1f} {pc('as_of'):6.1f} {pc('change'):7.1f} {dec:8.1f}% {cost:8.4f} {p50:6.2f}")
    g = {r["qid"]: r["verdict"] == "CORRECT" for r in out if r["arm"] == "graph"}
    for other in ("rag_filter", "rag_mixed", "rag_full", "rag_pinned"):
        o = {r["qid"]: r["verdict"] == "CORRECT" for r in out if r["arm"] == other}
        if not g or not o:
            continue
        ks = sorted(g); b = sum(1 for k in ks if g[k] and not o[k]); c = sum(1 for k in ks if o[k] and not g[k])
        lines.append(f"graph vs {other}: graph-only correct {b}, {other}-only correct {c}, "
                     f"McNemar p = {mcnemar([g[k] for k in ks], [o[k] for k in ks]):.2g}")
    txt = "\n".join(lines)
    (outd / "score.txt").write_text(txt + "\n")
    print(txt)


def extra_baselines():
    """Fairness fix, added after the first grading: the RAG arms above indexed the numbered sections only, so they never
    saw the label's own RECENT MAJOR CHANGES list, which the graph stores as CHANGED relations. Two stronger baselines
    that do see it, answered and graded by exactly the same code (graph answers untouched):
      rag_full   : both versions + the Recent Major Changes text, all in one index, top 6 (plain retrieval)
      rag_pinned : same, but the Recent Major Changes text is ALWAYS given, plus the top 5 passages (most generous)
    Writes bench/runs/changes-2026-answer-fair/."""
    import concurrent.futures as cf
    vers = _setup()
    from run import PROMPT
    from labelproof.llm import chat
    from labelproof.hybrid import Hybrid
    cur = json.load(open(labels.OPENFDA))
    H = Hybrid()
    qs = load_sealed()
    outd = HERE / "runs" / "changes-2026-answer-fair"
    outd.mkdir(parents=True, exist_ok=True)
    if (outd / "answers.jsonl").exists():
        sys.exit("already answered")

    def chunks(v):
        return [c for s in sorted(v.sections, key=int) for c in v.sections[s]]

    def top(key, texts, q, k):
        s = H.scores(key, texts, q)
        return [texts[i] for i in sorted(range(len(texts)), key=lambda i: -s[i])[:k]]

    jobs = []
    for q in qs:
        v1, v2 = vers[q["v_old"]], vers[q["v_new"]]
        rmc = [f"RECENT MAJOR CHANGES: {t}" for t in cur.get(q["set_id"], {}).get("recent_major_changes", [])]
        texts = chunks(v1) + chunks(v2) + rmc
        jobs.append((q, "rag_full", top(v1.vid + "+" + v2.vid + "+rmc", texts, q["question"], K)))
        jobs.append((q, "rag_pinned", rmc + [t for t in top(v1.vid + "+" + v2.vid + "+rmc", texts, q["question"], K) if t not in rmc][:K - 1]))

    def one(job):
        q, arm, ctx = job
        numbered = "\n\n".join(f"[{i+1}] {p}" for i, p in enumerate(ctx))
        t0 = time.perf_counter()
        ans, meta = chat([{"role": "system", "content": PROMPT},
                          {"role": "user", "content": f"Passages:\n{numbered}\n\nQuestion: {q['question']}"}])
        return {"qid": q["qid"], "kind": q["kind"], "arm": arm, "n_ctx": len(ctx), "answer": ans,
                "answer_s": round(time.perf_counter() - t0, 3), **meta}

    with cf.ThreadPoolExecutor(16) as ex, open(outd / "answers.jsonl", "w", encoding="utf-8") as f:
        for rec in ex.map(one, jobs):
            f.write(json.dumps(rec) + "\n")
    # graph answers are copied unchanged from the main run so both are graded side by side in one table
    with open(outd / "answers.jsonl", "a", encoding="utf-8") as f:
        for l in open(HERE / "runs" / "changes-2026-answer" / "answers.jsonl", encoding="utf-8"):
            if json.loads(l)["arm"] == "graph":
                f.write(l)
    print("wrote", outd / "answers.jsonl")


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "answer":
        answers(limit=int(sys.argv[2]) if len(sys.argv) > 2 else None)
    elif cmd == "fair":
        extra_baselines()
    elif cmd == "grade":
        grade(*sys.argv[2:3])
    elif cmd == "table":
        table(*sys.argv[2:3])
    else:
        {"build": build, "score": score}[cmd]()
