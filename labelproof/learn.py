"""Rewire-style learning, on DEV ONLY: the engine learns new ontology rules ("word -> label section")
from its own routing misses, keeps a rule only if it fixes more questions than it breaks on a
held-out half of dev, and records every decision in the graph (SelfGraph decisions) so each
rule can be seen and undone. Test questions are never read here.

  python -m labelproof.learn            # learn, write learned_rules.json + graph decisions
  python -m labelproof.learn --undo W   # reverse one rule (marks its decision 'reversed')
"""
import argparse, json, random, re
from collections import Counter, defaultdict
from pathlib import Path
from . import labels, graph as G
from .graph import SECTION_TYPES

HERE = Path(__file__).resolve().parents[1]
RULES = HERE / "learned_rules.json"
WORD = re.compile(r"[a-z][a-z\-]{3,}")
STOP = set("""what which when where does with that this from into have been about there their would should could
patients patient drug drugs dose doses label labeling information recommended used using take taking other these those
than more most less such also only after before during while being were they them your than each between""".split())
SEC_TYPE = {n: t for n, (t, _) in SECTION_TYPES.items()}


def dev_items():
    data = labels.ROOT / "data/fdarx/FDARxBench-main/data"
    dev = set((HERE / "splits/dev_qids.txt").read_text().split())
    rows = {json.loads(l)["set_id"]: json.loads(l) for l in open(data / "labels/labels.jsonl", encoding="utf-8")}
    offs = json.load(open(labels.OFDA_SECS)) if labels.OFDA_SECS.exists() else {}
    items = []
    for q in map(json.loads, open(data / "qa/qa.jsonl", encoding="utf-8")):
        if q["qid"] not in dev or q["question_type"] == "refusal":
            continue
        ch = rows[q["set_id"]]["chunks"]
        secs = labels.official_sections(ch, labels.section_of_chunks(ch), offs.get(q["set_id"]))
        gold = {SEC_TYPE.get(secs[c["doc_chunk_index"]]) for c in q["context"] if c.get("doc_chunk_index") is not None}
        gold.discard(None)
        if gold:
            items.append((q["qid"], q["question"], q["drug_name"], gold))
    return items


def routed(g, question, extra):
    rep = g.check_answerable(question)
    out = {m for t in rep.terms if t.status == "type" for m in t.matches if m in set(SEC_TYPE.values())}
    words = set(WORD.findall(question.lower()))
    out |= {sec for w, sec in extra.items() if w in words}
    return out


def learn(min_support=4, seed=7):
    g = G.open_graph()
    items = dev_items()
    random.Random(seed).shuffle(items)
    half = len(items) // 2
    fit, hold = items[:half], items[half:]
    base = {qid: routed(g, q, {}) for qid, q, _, _ in items}
    # candidate rules from misses on the fit half: a word that keeps appearing when a gold section is not routed
    cand = Counter()
    for qid, q, drug, gold in fit:
        dn = set(WORD.findall(drug.lower()))
        for sec in gold - base[qid]:
            for w in set(WORD.findall(q.lower())) - STOP - dn:
                cand[(w, sec)] += 1
    rules, log = {}, []
    hit = lambda r, gold: bool(r & gold)
    for (w, sec), n in cand.most_common(200):
        if n < min_support or w in rules:
            continue
        def delta(part):
            fixed = broke = 0
            for qid, q, _, gold in part:
                if w not in set(WORD.findall(q.lower())):
                    continue
                before = base[qid] | {s for ww, s in rules.items() if ww in q.lower()}
                after = before | {sec}
                fixed += (not hit(before, gold)) and hit(after, gold)
                broke += len(after - gold) > len(before - gold) and not (gold - before)  # adds only noise
            return fixed, broke
        f1, b1 = delta(fit); f2, b2 = delta(hold)
        keep = f1 > b1 and f2 > b2  # must help on BOTH halves of dev
        log.append({"rule": f"'{w}' -> {sec}", "word": w, "section": sec, "support": n,
                    "fit": {"fixed": f1, "noise": b1}, "holdout": {"fixed": f2, "noise": b2}, "adopted": keep})
        if keep:
            rules[w] = sec
    RULES.write_text(json.dumps({"rules": rules, "log": log}, indent=1))
    for e in log:
        if e["adopted"]:
            g.entities.create(e["rule"], "LearnedRule", properties={"word": e["word"], "section": e["section"]}) \
                if not g.entities.get(f"learnedrule:{e['rule'].lower()}") else None
    for e in log:
        if e["adopted"]:
            g.decisions.create(f"Adopt ontology rule {e['rule']}", rationale=json.dumps({"fit": e["fit"], "holdout": e["holdout"]}),
                               id=f"decision:rule-{e['word']}-{e['section'].lower()}")
    print(f"{sum(e['adopted'] for e in log)} rules adopted of {len(log)} tried; saved {RULES}")
    return rules


def undo(word):
    d = json.loads(RULES.read_text())
    sec = d["rules"].pop(word, None)
    RULES.write_text(json.dumps(d, indent=1))
    if sec:
        G.open_graph().decisions.update(f"decision:rule-{word}-{sec.lower()}", status="reversed")
    print("reversed" if sec else "no such rule", word, sec)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--undo")
    a = ap.parse_args()
    undo(a.undo) if a.undo else learn()
