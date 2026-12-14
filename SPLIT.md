# How the test split was made (diverse and faithful)

FDARxBench publishes one evaluation set and no official split. Following the organisers' rule ("make sure the split is diverse and faithful"), we froze our own split **before any model run**. Run `python -m labelproof.split --data <FDARxBench>/data --check` to re-derive it and compare hashes.

**Rules**
1. **By label, no leakage:** a drug's label and all its questions sit in dev or in test, never both.
2. **Diverse:** labels are stratified by Rx/OTC and label length inside each drug class (openFDA pharmacologic class). Every class with 2+ labels appears in both halves. Single-label classes go to test, so **test covers all 84 drug classes**.
3. **Faithful:** 200 seeded draws were scored **only on metadata**, as the distance between each half's mix and the full benchmark. The lowest worst-case distance won (seed 20261286). No answers, model outputs or retrieval scores were used. All 200 scores are in `splits/split_audit.json`.
4. **Dev is for tuning only.** Every threshold, prompt and learned rule comes from dev. Test is run once by `make eval`.

**Size:** test **14,552 questions / 590 labels**; dev 2,655 questions / 110 labels.

**Distance from the full benchmark** (total variation; 0% = identical mix):

| Mix | Test | Dev |
|---|---|---|
| question_type | 0.33% | 1.82% |
| source | 0.04% | 0.24% |
| rx_otc | 0.19% | 1.02% |
| route | 0.21% | 1.17% |
| length | 0.18% | 0.96% |

**Question types:**

| Type | Full benchmark | Test | Dev |
|---|---|---|---|
| refusal | 3934 (22.9%) | 3308 (22.7%) | 626 (23.6%) |
| factual | 7803 (45.3%) | 6590 (45.3%) | 1213 (45.7%) |
| multihop | 3398 (19.7%) | 2922 (20.1%) | 476 (17.9%) |
| numeric | 1024 (6.0%) | 857 (5.9%) | 167 (6.3%) |
| list | 1048 (6.1%) | 875 (6.0%) | 173 (6.5%) |

Hashes of every split file, the metadata and the source data: `splits/SHA256SUMS`.
