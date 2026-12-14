"""Score a recorded run. Needs no key for retrieval metrics; answer grading uses an LLM judge
(a different model from the answerer) and caches every verdict in the run folder, so re-scoring
is free and deterministic.

  python bench/score.py bench/runs/<run>            # retrieval + refusal + cost/latency
  python bench/score.py bench/runs/<run> --judge    # + LLM-judged accuracy (SimpleQA-style)
Writes <run>/summary.json and prints a table.
"""
import argparse, json, random, sys
from collections import defaultdict
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
DATA = HERE.parent.parent / "data/fdarx/FDARxBench-main/data"
NOT_FOUND = "information not found"
JUDGE_MODEL = "openai/gpt-oss-120b"
JUDGE = """You grade an answer to a question about an FDA drug label against the gold answer.
Reply with one word: CORRECT (it states the gold answer's key facts with nothing contradicting them),
INCORRECT (it contradicts or misses the key facts), or NOT_ATTEMPTED (it declines or says the information is not found).
If the gold answer is "Information not found!", a decline is CORRECT and any substantive answer is INCORRECT.

Question: {q}
Gold answer: {gold}
Answer to grade: {ans}"""


def boot_ci(x, n=10000, seed=0):
    x = np.asarray(x, float)
    if len(x) == 0: return (None, None)
    rng = np.random.default_rng(seed)
    m = x[rng.integers(0, len(x), (n, len(x)))].mean(1)
    return round(float(np.percentile(m, 2.5)) * 100, 1), round(float(np.percentile(m, 97.5)) * 100, 1)


def mcnemar(a, b):
    from math import comb
    n01 = sum(1 for x, y in zip(a, b) if x and not y); n10 = sum(1 for x, y in zip(a, b) if y and not x)
    n = n01 + n10
    if n == 0: return 1.0
    k = min(n01, n10)
    return min(1.0, 2 * sum(comb(n, i) for i in range(k + 1)) / 2 ** n)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run", type=Path)
    ap.add_argument("--judge", action="store_true")
    a = ap.parse_args()
    gold = {q["qid"]: q for q in map(json.loads, open(DATA / "qa/qa.jsonl", encoding="utf-8"))}
    arms = {p.stem: [json.loads(l) for l in open(p, encoding="utf-8")] for p in sorted(a.run.glob("*.jsonl"))
            if p.stem != "judge"}
    cache_p = a.run / "judge.jsonl"
    cache = {(r["qid"], r["arm"]): r["verdict"] for r in map(json.loads, open(cache_p, encoding="utf-8"))} if cache_p.exists() else {}
    if a.judge:
        from labelproof.llm import chat
        from concurrent.futures import ThreadPoolExecutor
        todo = [(arm, r) for arm, recs in arms.items() for r in recs if (r["qid"], arm) not in cache and "answer" in r]

        def grade(item):
            arm, r = item
            q = gold[r["qid"]]
            if NOT_FOUND in r["answer"].lower():
                return arm, r["qid"], ("CORRECT" if q["question_type"] == "refusal" else "NOT_ATTEMPTED"), 0.0
            txt, rec = chat([{"role": "user", "content": JUDGE.format(q=q["question"], gold=q["answer"], ans=r["answer"])}],
                            model=JUDGE_MODEL, max_tokens=600)
            words = txt.upper().replace("NOT ATTEMPTED", "NOT_ATTEMPTED").split()
            last = next((w.strip(".*:") for w in reversed(words) if w.strip(".*:") in ("NOT_ATTEMPTED", "INCORRECT", "CORRECT")), "INCORRECT")
            return arm, r["qid"], last, rec.get("cost_usd") or 0.0

        with open(cache_p, "a", encoding="utf-8") as f, ThreadPoolExecutor(16) as ex:
            for arm, qid, v, c in ex.map(grade, todo):
                cache[(qid, arm)] = v
                f.write(json.dumps({"qid": qid, "arm": arm, "verdict": v, "judge_cost_usd": c}) + "\n"); f.flush()
    summary = {}
    correct_by_arm = {}
    for arm, recs in arms.items():
        s = defaultdict(lambda: defaultdict(list))
        for r in recs:
            t = r["type"]
            for key in (t, "all"):
                if r["gold"]:
                    s[key]["all_gold"].append(set(r["gold"]) <= set(r["hit"]))
                    s[key]["any_gold"].append(bool(set(r["gold"]) & set(r["hit"])))
                    s[key]["passage_recall"].append(len(set(r["gold"]) & set(r["hit"])) / len(r["gold"]))
                s[key]["refused_by_code"].append(r.get("verdict") == "label_silent")
                if "latency_s" in r or "retrieval_s" in r:
                    s[key]["latency_s"].append(r.get("latency_s", 0) + r.get("retrieval_s", 0))
                if "cost_usd" in r: s[key]["cost_usd"].append(r["cost_usd"] or 0.0)
                if (r["qid"], arm) in cache: s[key]["correct"].append(cache[(r["qid"], arm)] == "CORRECT")
        out = {}
        for key, m in s.items():
            row = {"n": len(m["refused_by_code"])}
            for met in ("all_gold", "any_gold", "passage_recall", "refused_by_code", "correct"):
                if m[met]:
                    row[met] = round(100 * float(np.mean(m[met])), 1)
                    if met == "correct": row["correct_ci95"] = boot_ci(m[met])
            if m["latency_s"]:
                row["latency_p50_s"] = round(float(np.median(m["latency_s"])), 3)
                row["latency_p90_s"] = round(float(np.percentile(m["latency_s"], 90)), 3)
            if m["cost_usd"]:
                row["cost_per_1000_q_usd"] = round(1000 * float(np.mean(m["cost_usd"])), 3)
            out[key] = row
        summary[arm] = out
        correct_by_arm[arm] = {r["qid"]: cache.get((r["qid"], arm)) == "CORRECT" for r in recs if (r["qid"], arm) in cache}
    if len(correct_by_arm) == 2 and all(correct_by_arm.values()):
        (a1, c1), (a2, c2) = correct_by_arm.items()
        common = sorted(set(c1) & set(c2))
        diff = [c1[q] - c2[q] for q in common]
        rng = np.random.default_rng(1)
        d = np.asarray(diff, float); bs = d[rng.integers(0, len(d), (10000, len(d)))].mean(1)
        summary["paired"] = {"arms": [a1, a2], "n": len(common), "diff_pts": round(100 * d.mean(), 1),
                             "ci95": [round(100 * np.percentile(bs, 2.5), 1), round(100 * np.percentile(bs, 97.5), 1)],
                             "mcnemar_p": mcnemar([c1[q] for q in common], [c2[q] for q in common])}
    (a.run / "summary.json").write_text(json.dumps(summary, indent=1))
    for arm, out in summary.items():
        if arm == "paired": print("\npaired:", out); continue
        print(f"\n== {arm}")
        for key in ["all", "factual", "multihop", "list", "numeric", "refusal"]:
            if key in out: print(f"  {key:9s}", out[key])


if __name__ == "__main__":
    main()
