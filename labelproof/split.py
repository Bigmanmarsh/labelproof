"""Freeze a diverse, faithful dev/test split once, before any LLM run, and hash it.

FDARxBench ships one evaluation set (no official split). The organisers' rule for
such benchmarks: the split must be DIVERSE and FAITHFUL. Here:

- Split BY LABEL: no drug appears in both halves (no leakage).
- STRATIFIED: labels are grouped by (Rx/OTC, label length) inside each drug class; 15% of
  each class goes to dev in proportion to its strata, and every class with 2+ labels appears in BOTH halves
  (diverse). Single-label classes go to test, so test keeps every class.
- FAITHFUL: 200 seeded draws are scored ONLY on metadata (question-type, source,
  Rx/OTC, route and length mix vs the full benchmark, as total-variation distance).
  The draw with the smallest worst-case distance wins. No answers, no model
  outputs and no retrieval scores are used to pick it. All 200 scores are saved.

Usage: python -m labelproof.split --data <FDARxBench-main/data>
       python -m labelproof.split --data ... --check   (fails if anything changed)
"""
import argparse, collections, hashlib, json, random, sys
from pathlib import Path

SEEDS = range(20261214, 20261214 + 200)
DEV_FRACTION = 0.15
SPLITS = Path(__file__).resolve().parent.parent / "splits"


def load(data: Path):
    labels = {}
    for l in open(data / "labels/labels.jsonl", encoding="utf-8"):
        r = json.loads(l); labels[r["set_id"]] = r          # 704 rows, 700 unique set_ids
    qa = [json.loads(l) for l in open(data / "qa/qa.jsonl", encoding="utf-8")]
    meta = json.loads((SPLITS / "label_meta.json").read_text())   # openFDA class/route, committed
    feats = {}
    for sid, r in labels.items():
        raw, n = r["label_raw"], len(r["label_raw"])
        feats[sid] = {"kind": "Rx" if "INDICATIONS" in raw.upper()[:20000] and "1 " in raw[:20000] else "OTC",
                      "length": "short" if n < 15000 else "medium" if n < 60000 else "long",
                      "class": meta[sid]["class"], "route": meta[sid]["route"]}
    return labels, qa, feats


def tvd(a, b):
    sa, sb = sum(a.values()), sum(b.values())
    return 0.5 * sum(abs(a[k] / sa - b[k] / sb) for k in set(a) | set(b))


KEYS = {"question_type": lambda q, f: q["question_type"], "source": lambda q, f: q["source"],
        "rx_otc": lambda q, f: f[q["set_id"]]["kind"], "route": lambda q, f: f[q["set_id"]]["route"],
        "length": lambda q, f: f[q["set_id"]]["length"]}


def score(dev_labels, qa, feats):
    out = {}
    for name, key in KEYS.items():
        full = collections.Counter(key(q, feats) for q in qa)
        dev = collections.Counter(key(q, feats) for q in qa if q["set_id"] in dev_labels)
        test = collections.Counter(key(q, feats) for q in qa if q["set_id"] not in dev_labels)
        out[name] = {"dev": round(tvd(dev, full), 4), "test": round(tvd(test, full), 4)}
    out["worst"] = max(max(v["dev"], v["test"]) for k, v in out.items() if k != "worst")
    return out


def draw(seed, feats):
    rng = random.Random(seed)
    by_class = collections.defaultdict(list)
    for sid in sorted(feats): by_class[feats[sid]["class"]].append(sid)
    dev = set()
    for cls, sids in sorted(by_class.items()):
        if len(sids) < 2: continue                       # singletons stay in test
        strata = collections.defaultdict(list)
        for s in sids: strata[(feats[s]["kind"], feats[s]["length"])].append(s)
        want = max(1, round(DEV_FRACTION * len(sids)))
        # proportional allocation per stratum (largest remainder), random within stratum
        keys = sorted(strata)
        exact = {k: want * len(strata[k]) / len(sids) for k in keys}
        take = {k: int(exact[k]) for k in keys}
        for k in sorted(keys, key=lambda k: (-(exact[k] - take[k]), rng.random()))[: want - sum(take.values())]:
            take[k] += 1
        picked = []
        for k in keys:
            rng.shuffle(strata[k]); picked += strata[k][: take[k]]
        dev |= set(picked[: len(sids) - 1])               # always leave >=1 in test
    return dev


def derive(data: Path):
    labels, qa, feats = load(data)
    trials = []
    for seed in SEEDS:
        dev_labels = draw(seed, feats)
        trials.append((score(dev_labels, qa, feats)["worst"], seed))
    best_seed = min(trials)[1]
    dev_labels = draw(best_seed, feats)
    dev = sorted(q["qid"] for q in qa if q["set_id"] in dev_labels)
    test = sorted(q["qid"] for q in qa if q["set_id"] not in dev_labels)
    assert not set(dev) & set(test)
    audit = {"rule": __doc__.strip().split("\n\n")[1], "chosen_seed": best_seed,
             "all_seed_worst_tvd": {s: w for w, s in trials},
             "distances_vs_full_benchmark": score(dev_labels, qa, feats),
             "labels": {"total": len(labels), "dev": len(dev_labels), "test": len(labels) - len(dev_labels)},
             "questions": {"dev": len(dev), "test": len(test)},
             "classes": {"total": len({f["class"] for f in feats.values()}),
                         "in_test": len({feats[s]["class"] for s in feats if s not in dev_labels}),
                         "in_dev": len({feats[s]["class"] for s in dev_labels})},
             "mix": {name: {"full": dict(collections.Counter(k(q, feats) for q in qa)),
                            "dev": dict(collections.Counter(k(q, feats) for q in qa if q["set_id"] in dev_labels)),
                            "test": dict(collections.Counter(k(q, feats) for q in qa if q["set_id"] not in dev_labels))}
                     for name, k in KEYS.items() if name != "route"}}
    return dev, test, sorted(dev_labels), audit


def sha(p: Path) -> str:
    """sha256 of the file with line endings normalised to LF (Windows checkouts write CRLF)."""
    return hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, type=Path)
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    dev, test, dev_labels, audit = derive(a.data)
    files = {"dev_qids.txt": dev, "test_qids.txt": test, "dev_labels.txt": dev_labels}
    if a.check:
        bad = [n for n, rows in files.items() if (SPLITS / n).read_text() != "\n".join(rows) + "\n"]
        sums = dict(l.split("  ")[::-1] for l in (SPLITS / "SHA256SUMS").read_text().split("\n") if l)
        bad += [n for n in list(files) + ["label_meta.json"] if sums.get(n) != sha(SPLITS / n)]
        print("split OK" if not bad else f"SPLIT CHANGED: {bad}")
        sys.exit(1 if bad else 0)
    for n, rows in files.items():
        (SPLITS / n).write_text("\n".join(rows) + "\n")
    (SPLITS / "split_audit.json").write_text(json.dumps(audit, indent=1))
    names = list(files) + ["label_meta.json", "split_audit.json"]
    data_sums = [f"{sha(a.data / f)}  data/{f}" for f in ("labels/labels.jsonl", "qa/qa.jsonl")]
    (SPLITS / "SHA256SUMS").write_text("\n".join([f"{sha(SPLITS / n)}  {n}" for n in names] + data_sums) + "\n")
    d = audit["distances_vs_full_benchmark"]
    print(f"seed {audit['chosen_seed']}: dev {len(dev)} Qs / {len(dev_labels)} labels, test {len(test)} Qs")
    print("worst distance vs full benchmark:", d["worst"], {k: v for k, v in d.items() if k != "worst"})
    print("classes:", audit["classes"])


if __name__ == "__main__":
    main()
