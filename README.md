# LabelProof

**Ask about any medicine. Get the exact line from its official FDA label: the label in force today, what changed, and "the label doesn't say" instead of a guess.**

Live: _(link after deploy)_ · Walkthrough video: _(Loom)_ · Launch video: _(link)_

> Orlistat's label said it was **contraindicated in pregnancy**. In September 2026 that line was **removed**.
> Plain search over label text still ranks the old sentence first (BM25 7.45 vs 3.95).
> LabelProof walks Drug → current label version → Contraindications and answers from the 2026 text, with the date it changed.

159 of the 700 labels in the public FDARxBench benchmark changed in 2026 after the benchmark was made. A system that reads last year's label gives last year's medical answer.

## What it does

| Feature | How the graph does it (SelfGraph on HydraDB 0.5.0) |
|---|---|
| **Ask a label** | Drug found by name, brand or generic alias → its **current** `HAS_LABEL` version → sections routed by the schema ontology ("pregnant" → Specific Populations) → only that version's passages go to the LLM, numbered. `check_citations` checks every cited sentence. |
| **"The label doesn't say"** | `check_answerable` lists the question's terms the graph doesn't hold. Any left that appear nowhere in that label version, weighted by rarity, make code refuse **before any LLM call**: $0, about 0 ms. |
| **What changed** | Each label version is a node. A newer version supersedes the old `HAS_LABEL` by `event_time`. `CHANGED` edges come from the label's own "Recent Major Changes". `as_of` reads the label on any past date. |
| **Check my medicines** | `INTERACTS_WITH` edges, one wherever a label's Interactions, Contraindications or Warnings text names another drug in the library, each carrying the sentence as evidence. |
| **Why this answer** | Every response returns its graph path (drug, version, sections, refusal terms). |

## Benchmark (FDARxBench, frozen split, same text, same LLM)

_(Filled by `make eval` after the one test run. Per question type, with 95% CIs, McNemar p, cost per 1,000 questions, and p50/p90 latency.)_

- **Data:** [FDARxBench](https://github.com/xiongbetty/FDARxBench) (Apache-2.0): 700 FDA labels, 17,207 questions. Pinned commit, hashes in `splits/SHA256SUMS`.
- **Split:** FDARxBench has no official split, so ours is stratified by label, **diverse** (test covers all 84 drug classes) and **faithful** (every mix within 0.33% of the full benchmark). It was picked on metadata only. See [SPLIT.md](SPLIT.md).
- **Baseline:** strong vector RAG: within-label hybrid search (stemmed BM25 + bge-small embeddings, z-score fused). It's the paper's own within-label setting made stronger, with the same k, prompt and LLM.
- **No overtuning:** thresholds, ontology and prompts are set on dev only. Test runs once. Every answer and judge verdict is saved, so `make eval` re-scores with no key and no database.

## Reproduce

```
pip install -r requirements-bench.txt
make data split        # download FDARxBench at the pinned commit, verify hashes and the split
make graph             # build the label graph (Kuzu locally, or HydraDB with HYDRA_URI set)
make bench-dev         # free retrieval run on dev
make eval              # re-score every recorded run from saved outputs
```

`bench/` is the harness: `run.py` (both arms), `score.py` (metrics, CIs, McNemar, judge cache), `runs/` (recorded outputs).

## Judges' checklist

| Asked for | Where |
|---|---|
| HydraDB ≥ 0.5.0 as the graph store | `Dockerfile` (hydradb:0.5.0), `start.sh`, live `/api/health` |
| SelfGraph turns text into the graph | `labelproof/graph.py` (insert.text with markdown chunking + facts, schema ontology, supersede), `engine.py` (search, check_answerable, retrieve, check_citations) |
| Public benchmark, real documents, gold answers | FDARxBench (above) |
| Beats vector RAG, same text, same LLM | Benchmark table |
| Accuracy, cost, latency per question; `make eval` | `bench/`, `Makefile` |
| Deployed product people can use | Live link above |
| Open source | Apache-2.0 |

## Limits (honest)

- A lookup tool over public labels, **not medical advice**.
- Interaction links mean "this label names that drug". Their absence is not proof of safety.
- 2026 versions come from an openFDA pull frozen on 14 Dec 2026 (`snapshot/`). Labels keep changing.
- The benchmark's own answers are pinned to the benchmark's label text (`as_of`). The 2026 versions are a product feature and never enter the benchmark score.
