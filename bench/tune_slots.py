"""DEV ONLY (slots variant). Pick how many of the 6 slots stay open to the best passages from ANY section
(routing would otherwise crowd them out on multihop questions); routed bonus on dev half A, confirm on dev half B. Test is never read.
Prints all-gold retrieval per bonus and question type, for the graph engine (hybrid inside the chosen version)."""
import hashlib, json, sys
from collections import defaultdict
from pathlib import Path
HERE = Path(__file__).resolve().parent; sys.path.insert(0, str(HERE.parent)); sys.path.insert(0, str(HERE))
from run import load_questions, gold_ids, chunk_hits, DATA
from labelproof import labels, graph as G
from labelproof.engine import Engine, WORD
from labelproof.hybrid import Hybrid

rows = {json.loads(l)["set_id"]: json.loads(l) for l in open(DATA / "labels/labels.jsonl", encoding="utf-8")}
versions = labels.load(); v1 = {s: vs[0].effective.isoformat() for s, vs in versions.items()}
eng = Engine(G.open_graphs(), [r["label_raw"] for r in rows.values()], ontology=G.open_ontology(), versions=versions,
             hybrid=Hybrid({s: r["chunks"] for s, r in rows.items()}))
GRID = [(1.5, b, m) for b in (2.0, 4.0) for m in (0, 1, 2, 3)]  # (kw weight, route bonus, open slots)
import numpy as np
z = lambda v: (np.asarray(v) - np.mean(v)) / (np.std(v) + 1e-9)
res = defaultdict(lambda: defaultdict(list))  # (half, bonus) -> type -> [hit]
for n, q in enumerate(load_questions("dev", None)):
    if q["question_type"] == "refusal": continue
    half = "A" if int(hashlib.sha1(q["qid"].encode()).hexdigest(), 16) % 2 == 0 else "B"
    d = eng.drug(q["question"], q["drug_name"]); lv = d and eng.version(d, v1[q["set_id"]])
    if not lv: continue
    secs = eng.sections(lv); rep = eng.onto.check_answerable(q["question"])
    routed = {m.lower() for t in rep.terms if t.status in ("type", "schema_only") for m in t.matches if m.lower() in secs}
    P = eng.passages(lv, secs); hyb = eng.rank_base(lv, P, q["question"])
    dname = set(WORD.findall(lv.split(":")[1].rsplit("-", 3)[0].replace("_", " ")))
    h, eng.hybrid = eng.hybrid, None; kw = z(eng.rank_base(lv, P, q["question"], dname)); eng.hybrid = h
    gold, ch = gold_ids(q), rows[q["set_id"]]["chunks"]
    for (w, b, m) in GRID:
        base = [hyb[i] + w * kw[i] for i in range(len(P))]
        top = sorted(range(len(P)), key=lambda i: -(base[i] + (b if P[i][0] in routed else 0)))[:6 - m]
        top += [i for i in sorted(range(len(P)), key=lambda i: -base[i]) if i not in top][:m]
        hit = chunk_hits([P[i][1] for i in top], ch)
        res[(half, (w, b, m))][q["question_type"]].append(gold <= hit)
    if n % 300 == 0: print(n, flush=True)
out = {}
for (half, b), by in sorted(res.items()):
    allv = [x for v in by.values() for x in v]
    out[f"{half} {b}"] = {"all": round(100 * sum(allv) / len(allv), 1), **{t: round(100 * sum(v) / len(v), 1) for t, v in sorted(by.items())}}
    print(f"{half} w,bonus,slots={b}", out[f"{half} {b}"])
bestA = max(GRID, key=lambda b: out[f"A {b}"]["all"])
print("chosen on A (w, bonus, slots):", bestA, "-> A:", out[f"A {bestA}"], "-> B:", out[f"B {bestA}"])
(HERE / "runs" / "tune_slots.json").write_text(json.dumps({"grid": out, "chosen_on_A": bestA}, indent=1))
