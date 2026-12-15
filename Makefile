PY ?= python
RUN ?= test-answer

.PHONY: data split graph serve bench-dev bench-test eval check

data:            ## download FDARxBench at the pinned commit and verify hashes
	$(PY) scripts/fetch_data.py

split: data      ## re-derive the frozen dev/test split and check it is unchanged
	$(PY) -m labelproof.split --data data/fdarx/FDARxBench-main/data --check

graph: data      ## build the label graph (Kuzu locally; HydraDB when HYDRA_URI is set)
	$(PY) scripts/build_graph.py && $(PY) scripts/build_interactions.py

serve:
	$(PY) -m uvicorn app:app --port 8000

bench-dev: split ## tune here only: free retrieval run, then LLM answers on dev
	$(PY) bench/run.py --split dev --mode retrieval --run dev-retrieval
	$(PY) bench/score.py bench/runs/dev-retrieval

bench-test: split ## the one frozen test run (needs OPENROUTER_API_KEY)
	$(PY) bench/run.py --split test --mode answer --run test-answer
	$(PY) bench/score.py bench/runs/test-answer --judge

eval: split      ## re-score every recorded run from saved answers and judge verdicts: no key, no database
	@for r in bench/runs/*/; do echo "== $$r"; \
	  if [ "$$(basename $$r)" = counts-2026 ]; then $(PY) bench/count_test.py table graded_v1.jsonl >/dev/null && $(PY) bench/count_test.py table || exit 1; \
	  elif [ -f $${r}graded.jsonl ]; then $(PY) bench/changed_test.py table $$(basename $$r) || exit 1; \
	  elif ls $$r*.jsonl >/dev/null 2>&1; then $(PY) bench/score.py $$r || exit 1; \
	  else cat $${r}score.txt; fi; done
