"""Sealed third test: questions that need EVERY label at once (list and count), which top-k retrieval cannot see whole.

Disclosed up front: this kind of question was chosen AFTER we saw that the largest gaps in the field come from
counting/listing across records. Gold comes from the FDA's own Recent Major Changes lists in the 2026 openFDA labels,
the same source the graph's CHANGED relations are built from, so the graph is partly reading its own answer key.
What it measures is whether a system can gather and count facts spread over 43 labels, not whether it knows them.

Questions are generated mechanically from those lists; none were written or edited by hand.
  which_year  : "Which drugs in the library have a Recent Major Change to the <Section> section dated in <YYYY>?"
  count_year  : "How many drugs in the library have a Recent Major Change to the <Section> section dated in <YYYY>?"
  which_month : "Which drugs in the library have a Recent Major Change to the <Section> section dated <Month YYYY>?"
  which_class : "Which <class> drugs in the library have any Recent Major Change listed?"  (classes with >= 2 drugs)
Gold = the set of drug names (or its size), straight from the parsed lists. Library = the 159 labels updated in 2026.

Systems (same LLM, same answer prompt as bench/run.py, each answered ONCE):
  rag        : hybrid ranker over every chunk of all 159 current labels + their Recent Major Changes text, top 6
  rag_wide   : same index, top 30 (five times the usual budget)
  rag_rmc    : the ranker over the Recent Major Changes texts only, top 10 (a RAG told where change facts live)
  ref_all    : reference, not a system: all 43 Recent Major Changes texts pasted into the prompt
  graph      : LabelProof: engine.change_feed() reads CHANGED relations from HydraDB, filtered by section/date/class
  graph_norel: ablation, added 15 Dec after the first run: the SAME graph read with SelfGraph's own search() over its
               passages (top 10 across the shards, each tagged with its label and version date), with no CHANGED,
               HAS_LABEL or IN_CLASS relations used. Run once (`ablate`), graded by the same code, kept in its own files.

Grading is mechanical (no LLM judge): drug names found in the answer vs the gold set (exact set match and F1);
for count questions, the first number in the answer that is not a year or a citation vs the gold count.

  python bench/count_test.py build    # seal bench/sealed/counts_2026.jsonl (once, before any system runs)
  python bench/count_test.py answer   # every system answers once -> bench/runs/counts-2026/answers.jsonl
  python bench/count_test.py grade    # mechanical grading -> graded.jsonl + score.txt (no key needed)
"""
import calendar, hashlib, json, re, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
from labelproof import labels  # noqa: E402

SEALED = HERE / "sealed" / "counts_2026.jsonl"
HASHF = HERE / "sealed" / "COUNTS-SEALED.txt"
RUN = HERE / "runs" / "counts-2026"
ARMS = ("rag", "rag_wide", "rag_rmc", "ref_all", "graph_norel", "graph")


def _versions():
    return labels.load(set(json.load(open(labels.CHANGED))))


def build():
    if SEALED.exists():
        sys.exit("already sealed")
    V = _versions()
    rec = []  # (drug, section name, 'YYYY-MM')
    classes = {}
    for sid in sorted(V):
        vs = V[sid]
        if len(vs) < 2 or not vs[1].recent_changes:
            continue
        name = vs[1].drug_name
        for ch in vs[1].recent_changes:
            for sec in dict.fromkeys(ch["sections"]):
                if sec in labels.SECTION_NAMES:
                    rec.append((name, labels.SECTION_NAMES[sec], ch["date"]))
        for c in labels.names(sid)[1].get("pharm_class_epc", []):
            classes.setdefault(c.replace(" [EPC]", ""), set()).add(name)
    qs = []

    def add(kind, question, gold, **kw):
        qs.append({"kind": kind, "question": question, "gold": sorted(gold), "gold_count": len(gold), **kw})

    by_year, by_month = {}, {}
    for d, s, ym in rec:
        by_year.setdefault((s, ym[:4]), set()).add(d)
        by_month.setdefault((s, ym), set()).add(d)
    for (s, y), g in sorted(by_year.items()):
        add("which_year", f"Which drugs in the library have a Recent Major Change to the {s} section dated in {y}?", g, section=s, period=y)
        add("count_year", f"How many drugs in the library have a Recent Major Change to the {s} section dated in {y}?", g, section=s, period=y)
    for (s, ym), g in sorted(by_month.items()):
        mon = f"{calendar.month_name[int(ym[5:])]} {ym[:4]}"
        add("which_month", f"Which drugs in the library have a Recent Major Change to the {s} section dated {mon}?", g, section=s, period=ym)
    for c, g in sorted(classes.items()):
        if len(g) >= 2:
            add("which_class", f"Which {c} drugs in the library have any Recent Major Change listed?", g, drug_class=c)
    for i, q in enumerate(qs):
        q["qid"] = f"cnt{i:04d}"
    body = "".join(json.dumps(q, sort_keys=True) + "\n" for q in qs)
    SEALED.write_text(body, encoding="utf-8")
    h = hashlib.sha256(body.encode()).hexdigest()
    HASHF.write_text(f"{h}  counts_2026.jsonl\nsealed {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} before any "
                     f"system answered it; {len(qs)} questions from {len(rec)} change records on "
                     f"{len({r[0] for r in rec})} labels\n")
    print(len(qs), "questions sealed:", h)


def load_sealed():
    body = SEALED.read_text(encoding="utf-8")
    if hashlib.sha256(body.encode()).hexdigest() != HASHF.read_text().split()[0]:
        sys.exit("sealed file changed since sealing: refusing")
    return [json.loads(l) for l in body.splitlines()]


def contexts(qs):
    from labelproof.hybrid import Hybrid
    from labelproof import graph as G
    from labelproof.engine import change_feed, feed_query
    V = _versions()
    cur = json.load(open(labels.OPENFDA))
    H = Hybrid()
    allc, rmc = [], []
    for sid in sorted(V):
        v = V[sid][-1]
        for s in sorted(v.sections, key=int):
            allc += [f"[{v.drug_name} label] {c}" for c in v.sections[s]]
        for t in cur.get(sid, {}).get("recent_major_changes", []):
            rmc.append(f"[{v.drug_name} label] RECENT MAJOR CHANGES: {t}")
    allc += rmc

    def top(key, texts, q, k):
        s = H.scores(key, texts, q)
        return [texts[i] for i in sorted(range(len(texts)), key=lambda i: -s[i])[:k]]

    graphs = G.open_graphs()
    for q in qs:
        out = {"rag": top("count-all", allc, q["question"], 6),
               "rag_wide": top("count-all", allc, q["question"], 30),
               "rag_rmc": top("count-rmc", rmc, q["question"], 10),
               "ref_all": list(rmc)}
        t0 = time.perf_counter()
        out["graph"] = change_feed(graphs, **feed_query(graphs, q["question"]))["context"]
        yield q, out, time.perf_counter() - t0


def answer():
    import concurrent.futures as cf
    from run import PROMPT
    from labelproof.llm import chat
    RUN.mkdir(parents=True, exist_ok=True)
    if (RUN / "answers.jsonl").exists():
        sys.exit("answers exist: each system answers once")
    qs = load_sealed()
    jobs = [(q, a, ctx, lat if a == "graph" else None) for q, out, lat in contexts(qs) for a, ctx in out.items()]

    def one(job):
        q, arm, ctx, lat = job
        numbered = "\n\n".join(f"[{i+1}] {p}" for i, p in enumerate(ctx))
        t0 = time.perf_counter()
        ans, meta = chat([{"role": "system", "content": PROMPT},
                          {"role": "user", "content": f"Passages:\n{numbered}\n\nQuestion: {q['question']}"}])
        return {"qid": q["qid"], "kind": q["kind"], "arm": arm, "n_ctx": len(ctx), "answer": ans,
                "retrieve_s": round(lat, 3) if lat is not None else None,
                "answer_s": round(time.perf_counter() - t0, 3), **meta}

    with cf.ThreadPoolExecutor(16) as ex, open(RUN / "answers.jsonl", "w", encoding="utf-8") as f:
        for rec in ex.map(one, jobs):
            f.write(json.dumps(rec) + "\n")
    print("wrote", RUN / "answers.jsonl")


def ablate():
    """graph_norel: the same graph without its relations. Answers once into answers_ablation.jsonl."""
    import concurrent.futures as cf
    from run import PROMPT
    from labelproof.llm import chat
    from labelproof import graph as G
    out = RUN / "answers_ablation.jsonl"
    if out.exists():
        sys.exit("ablation answers exist: it answers once")
    V = _versions()
    name = {v.vid: v.drug_name for vs in V.values() for v in vs}
    graphs = G.open_graphs()
    qs = load_sealed()

    def ctx(q):
        t0 = time.perf_counter()
        hits = [h for g in graphs for h in g.search(q["question"], k=10).hits if h.kind == "passage" and h.passage]
        hits = sorted(hits, key=lambda h: -float(h.score))[:10]
        P = []
        for h in hits:
            vid = h.passage.source_id.split(":", 1)[1]
            nm = name.get(vid) or vid.split("@")[0].replace("_", " ")
            P.append(f"[{nm} label, version {vid.split('@')[-1]}] {h.passage.text}")
        return P, time.perf_counter() - t0

    C = {}
    for q in qs:  # graph searches one at a time (the local graph files are not safe to search from many threads)
        C[q["qid"]] = ctx(q)

    def one(q):
        P, lat = C[q["qid"]]
        numbered = "\n\n".join(f"[{i+1}] {p}" for i, p in enumerate(P))
        t0 = time.perf_counter()
        ans, meta = chat([{"role": "system", "content": PROMPT},
                          {"role": "user", "content": f"Passages:\n{numbered}\n\nQuestion: {q['question']}"}])
        return {"qid": q["qid"], "kind": q["kind"], "arm": "graph_norel", "n_ctx": len(P), "answer": ans,
                "retrieve_s": round(lat, 3), "answer_s": round(time.perf_counter() - t0, 3), **meta}

    with cf.ThreadPoolExecutor(8) as ex, open(out, "w", encoding="utf-8") as f:
        for rec in ex.map(one, qs):
            f.write(json.dumps(rec) + "\n")
    print("wrote", out)


def _names():
    V = _versions()
    return sorted({vs[-1].drug_name for vs in V.values()}, key=len, reverse=True)


def norm(t):
    """Grader fix v2 (published with v1): the LLM writes U+202F/U+00A0 spaces and U+2011 hyphens, and lists a
    multi-ingredient name as 'A, B, and C'. Both sides are normalized the same way; answers are never changed."""
    t = re.sub(r"[\u00a0\u2007\u202f\u2009\u200a]", " ", t)
    t = re.sub(r"[\u2010\u2011\u2012\u2013\u2014]", "-", t)
    t = re.sub(r",?\s+and\s+", ", ", t.lower())
    return re.sub(r"\s+", " ", t)


def found_names(ans, names):
    low, hit = norm(ans), set()
    for n in names:  # longest first; a name inside a longer matched name is not counted twice
        m = re.search(r"(?<![a-z0-9])" + re.escape(norm(n)) + r"(?![a-z0-9])", low)
        if m:
            hit.add(n)
            low = low[:m.start()] + " " * (m.end() - m.start()) + low[m.end():]
    return hit


def first_count(ans):
    s = re.sub(r"\[\d+\]", " ", norm(ans))
    for m in re.finditer(r"(?<![\d.\-/])(\d{1,3})(?![\d.\-/])", s):
        return int(m.group(1))
    words = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve".split())}
    m = re.search(r"\b(" + "|".join(words) + r")\b", s.lower())
    return words[m.group(1)] if m else None


def grade(v1=False):
    """v2 (current) uses norm(); v1 is the first grading, kept as graded_v1.jsonl / score_v1.txt."""
    out = RUN / ("graded_v1.jsonl" if v1 else "graded.jsonl")
    _grade_file(RUN / "answers.jsonl", out)
    if not v1 and (RUN / "answers_ablation.jsonl").exists():
        _grade_file(RUN / "answers_ablation.jsonl", RUN / "graded_ablation.jsonl")
    table(out)


def _grade_file(src, out):
    if not out.exists():
        names = _names()
        gold = {q["qid"]: q for q in load_sealed()}
        with open(out, "w", encoding="utf-8") as f:
            for l in open(src, encoding="utf-8"):
                r = json.loads(l); q = gold[r["qid"]]
                if q["kind"] == "count_year":
                    c = first_count(r["answer"])
                    r.update(pred_count=c, correct=c == q["gold_count"], f1=float(c == q["gold_count"]))
                else:
                    got, g = found_names(r["answer"], names), set(q["gold"])
                    tp = len(got & g)
                    p = tp / len(got) if got else 0.0; rc = tp / len(g)
                    r.update(pred=sorted(got), correct=got == g, f1=round(2 * p * rc / (p + rc), 4) if tp else 0.0)
                f.write(json.dumps(r) + "\n")


def table(graded=None):
    from score import mcnemar
    graded = Path(graded or RUN / "graded.jsonl")
    rows = [json.loads(l) for l in open(graded, encoding="utf-8")]
    if graded.name == "graded.jsonl" and (RUN / "graded_ablation.jsonl").exists():
        rows += [json.loads(l) for l in open(RUN / "graded_ablation.jsonl", encoding="utf-8")]
    kinds = ["which_year", "count_year", "which_month", "which_class"]
    nq = len({r["qid"] for r in rows})
    L = [f"Sealed counting test: {nq} questions ({HASHF.read_text().split()[0][:12]}), mechanical grading",
         "exact = the answer names exactly the gold drugs (or gives the gold count); F1 = partial credit on drug lists",
         f"{'system':<11} {'exact':>6} {'F1':>6} " + " ".join(f"{k:>11}" for k in kinds) + f" {'$/1k q':>8} {'p50 s':>6}"]
    for a in ARMS:
        R = [r for r in rows if r["arm"] == a]
        if not R:
            continue
        ex = 100 * sum(r["correct"] for r in R) / len(R)
        f1 = 100 * sum(r["f1"] for r in R) / len(R)
        per = []
        for k in kinds:
            K = [r for r in R if r["kind"] == k]
            per.append(f"{100 * sum(r['correct'] for r in K) / len(K):11.1f}" if K else f"{'-':>11}")
        cost = 1000 * sum(r.get("cost_usd") or 0 for r in R) / len(R)
        lat = sorted((r.get("retrieve_s") or 0) + r["answer_s"] for r in R)[len(R) // 2]
        L.append(f"{a:<11} {ex:6.1f} {f1:6.1f} " + " ".join(per) + f" {cost:8.4f} {lat:6.2f}")
    g = {r["qid"]: r["correct"] for r in rows if r["arm"] == "graph"}
    for a in ARMS[:-1]:
        o = {r["qid"]: r["correct"] for r in rows if r["arm"] == a}
        ids = sorted(set(g) & set(o))
        if ids:
            b = sum(g[i] and not o[i] for i in ids); c = sum(o[i] and not g[i] for i in ids)
            L.append(f"graph vs {a}: graph-only correct {b}, {a}-only correct {c}, McNemar p = {mcnemar([g[i] for i in ids], [o[i] for i in ids]):.2g}")
    L.append("ref_all is a reference (every change list pasted in), not a retrieval system.")
    if any(r["arm"] == "graph_norel" for r in rows):
        L.append("graph_norel is an ablation added after the first run: the same graph read by SelfGraph search() without its relations.")
    if graded.name == "graded_v1.jsonl":
        L.insert(0, "FIRST GRADING (v1): its name matcher missed U+202F spaces and 'A, B, and C' names; superseded by score.txt")
    (RUN / ("score_v1.txt" if graded.name == "graded_v1.jsonl" else "score.txt")).write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L))


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "table" and len(sys.argv) > 2:
        table(RUN / sys.argv[2])
    else:
        {"build": build, "answer": answer, "ablate": ablate, "grade": grade, "table": table}[cmd]()
