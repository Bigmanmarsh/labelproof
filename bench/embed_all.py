"""Pre-compute and cache the baseline's MiniLM embeddings for every label (slow on CPU; resumable)."""
import json, sys, time
from pathlib import Path
HERE = Path(__file__).resolve().parent; sys.path.insert(0, str(HERE.parent)); sys.path.insert(0, str(HERE))
from run import StrongRAG, DATA
rows = {json.loads(l)["set_id"]: json.loads(l) for l in open(DATA / "labels/labels.jsonl", encoding="utf-8")}
only = set((HERE.parent / "splits" / f"{sys.argv[1]}_labels.txt").read_text().split()) if len(sys.argv) > 1 and sys.argv[1] == "dev" else None
rag = StrongRAG(rows); t = time.time()
for i, sid in enumerate(sorted(only or rows)):
    rag._label(sid); rag.cache.clear()
    if i % 20 == 0: print(i, round(time.time() - t), "s", flush=True)
print("done", round(time.time() - t), "s")
