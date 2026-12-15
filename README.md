# LabelProof

**Ask about any medicine. Get the exact line from its official FDA label: the label in force today, what changed, and "the label doesn't say" instead of a guess.**

**Live: https://labelproof-taupe.vercel.app** · Engine (HydraDB 0.5.0 + SelfGraph): [Hugging Face Space](https://huggingface.co/spaces/Bigmanmarsh/labelproof), API `https://bigmanmarsh-labelproof.hf.space/lp/api/health` · Walkthrough video: [Loom](https://www.loom.com/share/7f03ec06c04441ec84f50459168b9144) · [Launch video](https://x.com/Mxrshxll_on_X/status/2132760160539930627) · [Article](https://x.com/Mxrshxll_on_X/status/2132745148794593547)

| At a glance | Result (same LLM and prompt for every system) |
|---|---|
| Sealed label-change test, 201 questions | **55.7%** vs 26.4% vector RAG (+29.4, p = 1e-9); vs strongest RAG 54.2% vs 39.8% (+14.4, p = 0.001) |
| Sealed counting test, 99 questions, graded by code | **88.9%** vs 59.6% vector RAG (+29.3, p = 2e-6); top-30 RAG 45.5%; every change list pasted in 36.4%; same graph with relations removed 0% |
| FDARxBench held-out test, 14,552 questions | **Tie**: 80.3% vs 80.1% (p = 0.34), 13% cheaper; reported as is, not rerun |
| Rerun every number | `make eval`: about a minute, no API key |

## How this meets the brief

| The brief asks for | Where it is |
|---|---|
| HydraDB as the graph DB | The live engine runs the official `ghcr.io/hydra-db/hydradb:0.5.0` binary (`space/space_app.py`), checkable at [`/lp/api/health`](https://bigmanmarsh-labelproof.hf.space/lp/api/health) (`"store": "HydraDBStore"`) |
| SelfGraph turns text into the graph | `labelproof/graph.py`: `insert.text` with markdown chunking and facts, schema ontology, supersede by `event_time`. `labelproof/engine.py`: `search`, `check_answerable`, `retrieve`, `check_citations` |
| An industry, and the tool a professional would trust | Medical: pharmacists checking a drug label before dispensing. Every answer quotes the label line, the version and its date |
| Every answer shows its path and its sources | "Why this answer" on every response: drug → label version → sections → numbered passages. Try [orlistat in pregnancy today](https://labelproof-taupe.vercel.app/?q=Is%20orlistat%20contraindicated%20in%20pregnancy%3F) and [the same question as of 2025](https://labelproof-taupe.vercel.app/?q=Is%20orlistat%20contraindicated%20in%20pregnancy%3F&asof=2025-01-01) |
| A graph doing work a vector index couldn't | Label Watch counts changes across every label from `CHANGED` relations: [which drugs changed their warnings in 2026?](https://labelproof-taupe.vercel.app/?library=Which%20drugs%20changed%20their%20Warnings%20and%20Precautions%20section%20in%202026%3F), or [watch orlistat, Invokana and celecoxib](https://labelproof-taupe.vercel.app/?watch=orlistat,%20Invokana,%20celecoxib). Counting test: 88.9% vs 59.6% |
| Public benchmark with real documents, gold answers and a test split | FDARxBench (700 FDA labels, 17,207 gold answers). It has no official split, so ours is label-stratified and picked on metadata only ([SPLIT.md](SPLIT.md), hashes in `splits/`). Plus two sealed tests built mechanically from the FDA's own 2026 change lists |
| Beat vector RAG on the same text with the same LLM | Sealed answer test 55.7 vs 26.4 (+29.4, p = 1e-9), and 54.2 vs 39.8 (+14.4) against the strongest RAG we could build. Counting test 88.9 vs 59.6 (+29.3, p = 2e-6). FDARxBench: a tie, 80.3 vs 80.1, reported as is |
| Accuracy, cost and latency per question | Every results table below has all three |
| `make eval` reruns every number | `make eval`: about a minute, no API key, re-scores every saved answer in `bench/runs/` |
| Who needs it, and would they pay | [Who pays](#who-pays) |
| Deployed product, open source, videos | [labelproof-taupe.vercel.app](https://labelproof-taupe.vercel.app) · Apache-2.0 · [Loom walkthrough](https://www.loom.com/share/7f03ec06c04441ec84f50459168b9144) · [launch video](https://x.com/Mxrshxll_on_X/status/2132760160539930627) |

LLM: `openai/gpt-oss-20b` for every system (OpenRouter or NanoGPT); judge `openai/gpt-oss-120b`.

> Orlistat's label said it was **contraindicated in pregnancy**. In September 2026 that line was **removed**.
> Plain search over label text still ranks the old sentence first (BM25 7.45 vs 3.95).
> LabelProof walks Drug → current label version → Contraindications and answers from the 2026 text, with the date it changed.

159 of the 700 labels in the public FDARxBench benchmark changed in 2026 after the benchmark was made. A system that reads last year's label gives last year's medical answer.

**Headline result (sealed test, answer accuracy, same LLM and prompt for every system):** on 201 questions about labels that changed in 2026, LabelProof answers **55.7%** correctly against **26.4%** for vector RAG over the same text (**+29.4 points**, 95% CI +20.4 to +37.8, McNemar p = 1e-9) and **25.4%** for RAG with a date filter (**+30.3**). Against the strongest baseline we could build, a RAG that also indexes each label's own Recent Major Changes list, the graph still wins **54.2 vs 39.8** (+14.4, CI +6.0 to +22.9, p = 0.001). On the public FDARxBench benchmark it ties strong RAG (80.3 vs 80.1) and costs 13% less. On a third sealed test, **99 questions that need every label at once** (which drugs changed their warnings in 2026, how many, which kinase inhibitors changed), the graph answers **88.9%** exactly right against **59.6%** for the best RAG (**+29.3**, CI +18.2 to +40.4, p = 2e-6) and 36.4% when every change list is pasted into the prompt. Every table is below, with the losses.

## What it does

| Feature | How the graph does it (SelfGraph on HydraDB 0.5.0) |
|---|---|
| **Ask a label** | Drug found by name, brand or generic alias → its **current** `HAS_LABEL` version → sections routed by the schema ontology ("pregnant" → Specific Populations) → only that version's passages go to the LLM, numbered. `check_citations` checks every cited sentence. |
| **"The label doesn't say"** | `check_answerable` lists the question's terms the graph doesn't hold. Any left that appear nowhere in that label version, weighted by rarity, make code refuse **before any LLM call**: $0, about 0 ms. |
| **Label Watch** | `change_feed` reads every `CHANGED` relation across all labels (paged), filtered by section, date or `IN_CLASS` drug class: your medicines' label changes, or "which drugs changed their warnings in 2026?" over the whole library, with the counted rows shown. |
| **What changed** | Each label version is a node. A newer version supersedes the old `HAS_LABEL` by `event_time`. `CHANGED` edges come from the label's own "Recent Major Changes". `as_of` reads the label on any past date. |
| **Check my medicines** | `INTERACTS_WITH` edges, one wherever a label's Interactions, Contraindications or Warnings text names another drug in the library, each carrying the sentence as evidence. |
| **Why this answer** | Every response returns its graph path (drug, version, sections, refusal terms). |

Screenshots of the live site, taken by `scripts/screenshots.mjs` from the one-click links above:

| Orlistat in pregnancy, today's label | The same question, label as of 2025 |
|---|---|
| ![Today's label: not contraindicated, removed 2026-09](docs/ask-today.png) | ![2025 label: contraindicated](docs/ask-2025.png) |
| **Label Watch** on orlistat, Invokana, celecoxib | **The whole library:** warnings changed in 2026 |
| ![Label Watch](docs/watch.png) | ![Library count](docs/library.png) |

## Headline: sealed label-change test, answer accuracy

`bench/sealed/changes_2026.jsonl`: 201 questions generated **mechanically** from the FDA's own *Recent Major Changes* lists for the 2026 label updates (43 labels, 67 changed sections), sealed with a sha256 (`bench/sealed/SEALED.txt`) before any system was scored. Three kinds per changed section: what the **current** label says, what the label said **on a past date**, and **what changed, and when**.

Every system's passages go to the same LLM (`openai/gpt-oss-20b`) with the same answer prompt as the FDARxBench run (`bench/run.py: PROMPT`). A different model (`openai/gpt-oss-120b`) grades each answer once, against the **full text of the changed section in both label versions**: CORRECT only if everything it states is backed by the version in force for that question and nothing is presented from the other version (for "what changed", it must also describe a change consistent with the FDA's list). Answers generated once, graded once: `bench/runs/changes-2026-answer/`.

| System (same LLM, same prompt) | all | current | on a date | what changed | declined | LLM $/1k q | p50 s |
|---|---|---|---|---|---|---|---|
| Vector RAG built once (benchmark text) | 22.9 | 35.8 | 32.8 | 0.0 | 50.2% | 0.054 | 2.24 |
| Vector RAG, both versions in one index | 26.4 | **49.3** | 26.9 | 3.0 | 39.8% | 0.035 | 2.55 |
| RAG + date filter | 25.4 | 38.8 | **35.8** | 1.5 | 44.3% | 0.037 | 2.51 |
| **LabelProof graph** | **55.7** | 46.3 | **35.8** | **85.1** | 24.9% | 0.042 | 2.38 |

- **Graph vs vector RAG: +29.4 points** (95% paired bootstrap CI +20.4 to +37.8), graph-only correct 78, RAG-only correct 19, McNemar p = 1.2e-9.
- **Graph vs RAG + date filter: +30.3** (CI +21.9 to +38.8), p = 9.6e-11.

**Stronger baselines, added after we checked our own fairness.** After the first grading we found that the three RAG systems above indexed the numbered sections only, so they never saw the label's own *Recent Major Changes* list, which the graph stores as `CHANGED` relations. That would make the "what changed" column unfair, so we built two stronger RAG systems that do see it and ran them once with the same code (graph answers untouched, all graded in one batch): `bench/runs/changes-2026-answer-fair/`.

| System | all | current | on a date | what changed |
|---|---|---|---|---|
| RAG, both versions + Recent Major Changes text in the index | 39.8 | 43.3 | 31.3 | 44.8 |
| RAG, same, with the Recent Major Changes text **always** given (most generous) | 39.3 | 41.8 | 26.9 | 49.3 |
| **LabelProof graph** (same answers, re-graded in this batch) | **54.2** | **46.3** | **35.8** | **80.6** |

- **Graph vs the strongest RAG: +14.4** (CI +6.0 to +22.9), McNemar p = 0.0013; vs the most generous: +14.9 (CI +6.5 to +22.9), p = 0.00076.
- The judge graded the graph's identical answers the same way 97.5% of the time across the two batches (55.7 vs 54.2).

**Where the graph's win comes from, honestly:** almost all of it is **"what changed, and when"** (80.6 vs 49.3 even when RAG is handed the change list), because the graph knows which two versions of which section to read and when each was in force. On "what does the label say now" and "what did it say on a date", a RAG with the right version or a date filter is about as good (46.3 vs 43.3–49.3; 35.8 vs 31.3–35.8). We don't claim a win there.

**What we tried and dropped before sealing:** a third test asking for the exact sentences added or removed. We dropped it unscored because the graph would run the same diff that makes the gold answers, so it would be grading itself.

## Sealed counting test: questions that need every label at once

`bench/sealed/counts_2026.jsonl`: **99 questions** generated mechanically from the FDA's own Recent Major Changes lists (75 change records on 43 labels): *which* drugs list a change to a section in a year or month, *how many*, and *which drugs of a class* list any change. Gold is the set of drug names (or its size). The file and its sha256 (`bench/sealed/COUNTS-SEALED.txt`) were committed and pushed (commit `e12613a`) **before any system answered**. Every system answered **once** (`bench/count_test.py answer`), same LLM (`openai/gpt-oss-20b`), same prompt as everywhere else. **Grading is mechanical, no LLM judge:** exact = the answer names exactly the gold drugs (or gives the gold count).

| System (same LLM, same prompt) | exact | F1 | which, year | how many | which, month | which, class | LLM $/1k q | p50 s |
|---|---|---|---|---|---|---|---|---|
| Vector RAG (hybrid, all 159 labels + their change lists), top 6 | 59.6 | 69.9 | 52.4 | 57.1 | 65.5 | 0.0 | 0.030 | 2.28 |
| Same, top 30 (5× the passages) | 45.5 | 57.9 | 23.8 | 38.1 | 58.2 | 0.0 | 0.086 | 3.50 |
| RAG over the change lists only, top 10 | 50.5 | 62.4 | 47.6 | 42.9 | 56.4 | 0.0 | 0.034 | 2.47 |
| Reference: all 43 change lists pasted into the prompt | 36.4 | 45.3 | 38.1 | 23.8 | 41.8 | 0.0 | 0.086 | 3.84 |
| Ablation: the same graph with its relations removed (SelfGraph `search()` over its passages, top 10, every version dated) | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.101 | 92.7* |
| **LabelProof graph** (`engine.change_feed` over `CHANGED` relations) | **88.9** | **93.4** | **85.7** | **85.7** | **90.9** | **100** | **0.020** | 2.92 |

- **Graph vs the best RAG: +29.3** (95% paired bootstrap CI +18.2 to +40.4), graph-only correct 34, RAG-only 5, McNemar p = 2.4e-6. vs top-30 RAG +43.4 (p = 2e-10); vs change-lists RAG +38.4 (p = 5e-9); vs everything pasted in +52.5 (p = 2e-13).
- **Ablation, relations removed (added 15 Dec, after the first run; code committed before it ran, run once, graded by the same code):** the same HydraDB/SelfGraph graph, read with SelfGraph's own `search()` and no `CHANGED`, `HAS_LABEL` or `IN_CLASS` relations, scores **0 of 99**. Search finds passages that mention "adverse reactions" and "2021", but not which labels *list a change*, so the model says "not found" on 87 questions and guesses wrong on 12. Graph-only correct 88, ablation-only 0, McNemar p = 7e-27. The gain comes from the relations, not from putting text in a graph. (*Its latency is local CPU search over four shards, not comparable.) Answers: `answers_ablation.jsonl`, `graded_ablation.jsonl`.
- More text makes RAG worse, not better: the answer model can't reliably filter and count across dozens of passages. The graph hands it the counted rows ("11 drugs match: …"), the way a database would.
- **Disclosed, so you can discount it:** we chose this kind of question *after* seeing that the field's biggest gaps come from counting across records. The gold comes from the same FDA lists the graph's `CHANGED` relations are built from, so the graph partly reads its own answer key; what this measures is gathering and counting facts spread over 43 labels, which top-k retrieval can't see whole. The graph still misses 11. A main cause, found after grading: 8 of the 75 listed changes hit a section that the same label lists twice with different dates, and our build keeps one `CHANGED` edge per label version and section (SelfGraph's supersede keeps the latest date), so the earlier date is lost. That's a modelling bug of ours, logged and **not** fixed before this run; fixing it now would be tuning on the test.
- **Grader fix, both published:** the first grading (`score_v1.txt`, graph 81.8 vs RAG 57.6) missed names the LLM wrote with U+202F spaces or as "A, B, and C". `norm()` in `bench/count_test.py` fixes the matcher for every system; no answer was changed or re-generated. `make eval` rebuilds both tables with no key.
- **Found on the way:** SelfGraph's `relations.list()` returns 50 items per page by default; a whole-graph scan must follow `next_cursor` (`engine._all_rels`). It's in our SelfGraph issue.
- **Found on the live engine:** on HydraDB 0.5.0, a type-wide scan (`relations.list(type="CHANGED")` over the whole graph) hits the 30 s query timeout (`cypher_edge_sources exceeded query timeout`), while it's instant on Kuzu. The live feed therefore reads each newer label version's `CHANGED` edges with one indexed `from_entity` lookup (`engine._changed_rels`), once at start. If the graph read still fails, the site serves the same rows built from the label data and the response says so in `via`.
- The same feed is a product feature: **Label Watch** on the site lists every change on your medicines' current labels, or answers "which drugs changed their warnings in 2026?" over the whole library.

## Benchmark (FDARxBench, frozen split, same text, same LLM)

Held-out **test**, run once after the config was frozen (commit "Freeze config before the one test run"): **14,552 questions**, LLM `openai/gpt-oss-20b` for both arms, judge `openai/gpt-oss-120b`. Full output: `bench/runs/test-answer/score.txt`.

| Question type | n | Graph correct (95% CI) | Strong RAG correct (95% CI) | Graph $/1k q | RAG $/1k q |
|---|---|---|---|---|---|
| **All** | 14,552 | **80.3** (79.6–80.9) | 80.1 (79.4–80.7) | **0.047** | 0.054 |
| Factual | 6,590 | **72.1** (71.0–73.2) | 69.0 (67.9–70.1) | 0.058 | 0.059 |
| Multihop | 2,922 | 70.2 (68.6–71.9) | **75.5** (73.9–77.0) | 0.058 | 0.062 |
| List | 875 | 90.5 (88.5–92.4) | 91.4 (89.5–93.3) | 0.063 | 0.063 |
| Numeric | 857 | 93.7 (92.0–95.2) | 95.2 (93.7–96.6) | 0.055 | 0.054 |
| "No answer" (refusal) | 3,308 | 99.5 | 99.3 | **0.008** | 0.036 |

- **Overall: a tie.** Paired difference +0.3 pts (95% CI −0.3 to +0.8), McNemar p = 0.34. We do not claim to beat strong RAG on this benchmark's single-version questions.
- **Where the graph wins:** factual questions (+3.1, CIs don't overlap), because ontology section routing finds the right section; "no answer" questions, 77.8% refused by code before any LLM call (p50 **0.18 s** vs 1.66 s, **4.5× cheaper**); **13% lower** LLM cost overall.
- **Where it loses:** multihop (−5.3), where routing to one section narrows passages that span sections. Logged as the next fix, not tuned on test.
- **Where it matters most:** labels that change. See the sealed test above: answers 55.7 vs 26.4 for vector RAG.
- Latency p50: graph 2.16 s, RAG 2.15 s (p90 3.97 s vs 3.86 s). Dev results (2,655 q) agreed: 79.8 vs 80.3, a tie.

- **Data:** [FDARxBench](https://github.com/xiongbetty/FDARxBench) (Apache-2.0): 700 FDA labels, 17,207 questions. Pinned commit, hashes in `splits/SHA256SUMS`.
- **Split:** FDARxBench has no official split, so ours is stratified by label, **diverse** (test covers all 84 drug classes) and **faithful** (every mix within 0.33% of the full benchmark). It was picked on metadata only. See [SPLIT.md](SPLIT.md).
- **Baseline:** strong vector RAG: within-label hybrid search (stemmed BM25 + MiniLM embeddings (the paper's dense retriever), z-score fused). It's the paper's own within-label setting made stronger, with the same k, prompt and LLM.
- **No overtuning:** thresholds, ontology and prompts are set on dev only. Test runs once. Every answer and judge verdict is saved, so `make eval` re-scores with no key and no database.

### Sealed test, retrieval only (free, run before the answer test)

`bench/sealed/changes_2026.jsonl`: 201 questions generated **mechanically** from the FDA's own *Recent Major Changes* lists (43 labels, 67 changed sections). The file's sha256 was written to `bench/sealed/SEALED.txt` before any system was scored. Gold = the label version and section, never a phrase, so nobody wrote or tuned the answers. Three kinds per changed section: the **current** text, the text **on a past date**, and **what changed** (needs both versions). Top 6 passages, same passage units and same hybrid ranker for every system. "ok" = the right version's changed section retrieved **and** no passage from a version not in force.

| System | all | current | on a date | what changed | outdated passages served |
|---|---|---|---|---|---|
| Vector RAG built once (benchmark text) | 26.4 | 0.0 | 79.1 | 0.0 | 33.3% |
| Vector RAG, both versions in one index | 18.4 | 19.4 | 0.0 | 35.8 | 34.1% |
| **Strong RAG + date filter** | 52.7 | **79.1** | **79.1** | 0.0 | 0.0% |
| **LabelProof graph, first run (the official result)** | **74.1** | 76.1 | 74.6 | **71.6** | 0.0% |
| LabelProof graph, second run after a route setting was changed (not counted) | 81.6 | 79.1 | 82.1 | 83.6 | 0.0% |

Honest notes: the date-filter RAG matches the graph on single-date questions; the graph's edge is **what changed**, because its `CHANGED` edges say which versions changed which section, so it reads that section in both (two lookups). We count the **first run**. After it, we changed one route setting, chosen on dev questions only, and ran this test a second time; that second run is shown so nothing is hidden, but it is **not** our result, because a test run after a change is no longer held out (`bench/runs/tune_route.json`). The answer test below used that later setting and was run once.

### Dev (practice) results so far, retrieval, free

2,655 dev questions, top 6. All-gold = every gold passage retrieved.

| | Graph | Strong RAG |
|---|---|---|
| All-gold, all types | 73.4 | 72.4 |
| Passage recall | 81.1 | 79.5 |
| "No answer" questions refused by code, $0, before any LLM call | 78.3% | 0% |
| p50 latency (retrieval) | 0.10 s | 0.015 s |

Retrieval alone is close to a tie. 224 of the 704 benchmark labels had lost their section headings (7,889 passages in "section 0"); `labelproof/labels.py: official_sections` re-tags each passage from the official openFDA section fields frozen in `snapshot/openfda_sections_2026-12-14.json` (section 0 now holds 789). Passage text is never changed.

## Hosting (all free)

- **Site:** `public/` on Vercel. If the engine is asleep or still starting, every example on the page falls back to an answer recorded from the same engine (`public/saved.json`, made by `scripts/record_examples.py`) and the page says so.
- **Engine:** two free Hugging Face Spaces running the same `space/` code, [main](https://huggingface.co/spaces/Bigmanmarsh/labelproof) and [backup](https://huggingface.co/spaces/Bigmanmarsh/labelproof-backup); each visitor starts on a random one (sharing the load), fails over to the other, then to recorded answers. On boot it pulls the official HydraDB 0.5.0 image from ghcr.io, runs `graph-node` with that image's own libraries on 127.0.0.1 with a random token, downloads this repo and the pinned data, builds the graph inside HydraDB (about 20 minutes), then serves the API at `/lp`. After 48 h with no visits the Space sleeps; the next visit wakes it.
- **Limits:** 30 LLM-backed calls per visitor per minute, 3,000 per day for the whole site.

## Reproduce

```
pip install -r requirements-bench.txt
make data split        # download FDARxBench at the pinned commit, verify hashes and the split
make graph             # build the label graph (Kuzu locally, or HydraDB with HYDRA_URI set)
make bench-dev         # free retrieval run on dev
make eval              # re-score every recorded run from saved outputs
python bench/changed_test.py score   # the sealed label-change test (refuses if the file's hash changed)
python bench/count_test.py table     # the sealed counting test, from saved answers
```

`bench/` is the harness: `run.py` (both arms), `score.py` (metrics, CIs, McNemar, judge cache), `runs/` (recorded outputs).

## Who pays

- **Pharmacies and pharmacy chains first.** A dispensing check costs far less than one error. About **$29 per pharmacy per month** for Label Watch alerts on the drugs they stock, plus cited answers.
- **Drug-information and clinical-software vendors** through an API, at about **$0.002 per answer**. Our LLM cost is about $0.00005 per question, so the margin holds.
- **Students and patients** use the free tier, which is also how pharmacists hear about it.

We showed it to pharmacy students (the founder is an optometry student). Their reaction: it would take a lot of the worry out of checking for outdated or wrong label information.

## Limits (honest)

- A lookup tool over public labels, **not medical advice**.
- Interaction links mean "this label names that drug". Their absence is not proof of safety.
- 2026 versions come from an openFDA pull frozen on 14 Dec 2026 (`snapshot/`). Labels keep changing.
- The benchmark's own answers are pinned to the benchmark's label text (`as_of`). The 2026 versions are a product feature and never enter the benchmark score.
