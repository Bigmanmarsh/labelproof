"""LabelProof benchmark harness: graph engine vs strong vector RAG on FDARxBench, same text, same LLM.

  python bench/run.py --split dev  --mode retrieval   # free: gold-passage recall + refusal decisions
  python bench/run.py --split dev  --mode answer      # LLM answers for both arms (needs key)
  python bench/run.py --split test --mode answer      # run ONCE, after everything is frozen on dev

Both arms read the benchmark's own label text (version 1 = FDARxBench snapshot; the engine is
pinned to it with as_of, so 2026 label changes never leak into benchmark answers).
Strong RAG = within-label hybrid search: stemmed BM25 + MiniLM dense (the paper's retriever), z-score fused, top k.
Every record (question, arm, context ids, answer, tokens, cost, latency) goes to runs/<run>/<arm>.jsonl,
so scoring can be re-run later with no key (bench/score.py).
"""
import argparse, json, re, sys, time
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from labelproof import labels, graph as G                      # noqa: E402
from labelproof.hybrid import Hybrid
from labelproof.engine import Engine                          # noqa: E402

DATA = labels.ROOT / "data/fdarx/FDARxBench-main/data"
SPLITS = HERE.parent / "splits"
PROMPT = ("Answer ONLY from the numbered FDA label passages. Cite passages as [n] after each sentence. "
          "If the passages do not contain the answer, reply exactly: Information not found!")


def load_questions(split, limit=None):
    keep = set((SPLITS / f"{split}_qids.txt").read_text().split())
    qs = [q for q in map(json.loads, open(DATA / "qa/qa.jsonl", encoding="utf-8")) if q["qid"] in keep]
    qs.sort(key=lambda q: q["qid"])
    return qs[:limit] if limit else qs


class StrongRAG:
    """Within-label hybrid retrieval (the paper's official within-label setting, made stronger)."""

    def __init__(self, label_rows, k=6):
        import Stemmer
        from fastembed import TextEmbedding
        from rank_bm25 import BM25Okapi
        self.k, self.rows, self.cache = k, label_rows, {}
        st = Stemmer.Stemmer("english")
        sw = set("a an the of in on for to and or with is are was were be by as at from that this it what which how does do can should".split())
        self.tok = lambda s: [st.stemWord(w) for w in re.findall(r"[a-z0-9]+", s.lower()) if w not in sw]
        # the FDARxBench paper's dense retriever (MiniLM), fused with stemmed BM25 = a stronger baseline than the paper's
        self.emb, self.BM25 = TextEmbedding("sentence-transformers/all-MiniLM-L6-v2"), BM25Okapi
        self.store = HERE / "cache" / "minilm"; self.store.mkdir(parents=True, exist_ok=True)

    def _label(self, sid):
        if sid not in self.cache:
            ch = self.rows[sid]["chunks"]
            f = self.store / f"{sid}.npy"
            if f.exists(): E = np.load(f)
            else:
                E = np.array(list(self.emb.embed(ch, batch_size=32)), dtype=np.float32); np.save(f, E)
            self.cache[sid] = (ch, E, self.BM25([self.tok(c) or ["_"] for c in ch]) if ch else None)
        return self.cache[sid]

    def retrieve(self, q):
        ch, E, bm = self._label(q["set_id"])
        if not ch: return [], []
        qv = np.array(list(self.emb.embed([q["question"]])), dtype=np.float32)[0]
        b, d = bm.get_scores(self.tok(q["question"])), E @ qv
        z = lambda v: (v - v.mean()) / (v.std() + 1e-9)
        idx = list(np.argsort(-(z(b) + z(d)))[: self.k])
        return [int(i) for i in idx], [ch[i] for i in idx]


def gold_ids(q):
    return {c["doc_chunk_index"] for c in q["context"] if c.get("doc_chunk_index") is not None}


def chunk_hits(texts, chunks):
    """Which benchmark chunks are contained in the retrieved texts (robust to re-chunking)."""
    blob = re.sub(r"\s+", " ", " ".join(texts)).lower()
    out = set()
    for i, c in enumerate(chunks):
        probe = re.sub(r"\s+", " ", c).lower().strip()[:160]
        if len(probe) > 20 and probe in blob:
            out.add(i)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="dev", choices=["dev", "test"])
    ap.add_argument("--mode", default="retrieval", choices=["retrieval", "answer"])
    ap.add_argument("--limit", type=int)
    ap.add_argument("--k", type=int, default=6)
    ap.add_argument("--run", default=None)
    ap.add_argument("--arms", default="graph,rag")
    a = ap.parse_args()
    rows = {}
    for l in open(DATA / "labels/labels.jsonl", encoding="utf-8"):
        r = json.loads(l); rows[r["set_id"]] = r
    versions = labels.load()
    v1_date = {sid: vs[0].effective.isoformat() for sid, vs in versions.items()}
    qs = load_questions(a.split, a.limit)
    run = HERE / "runs" / (a.run or f"{a.split}-{a.mode}-{time.strftime('%Y%m%d-%H%M')}")
    run.mkdir(parents=True, exist_ok=True)
    llm = None
    if a.mode == "answer":
        from labelproof.llm import chat
        llm = chat
    arms = a.arms.split(",")
    eng = Engine(G.open_graphs(), [r["label_raw"] for r in rows.values()], k_passages=a.k,
                 llm=llm, ontology=G.open_ontology(), versions=versions, hybrid=Hybrid({s: r["chunks"] for s, r in rows.items()})) if "graph" in arms else None
    rag = StrongRAG(rows, k=a.k) if "rag" in arms else None
    outs = {arm: open(run / f"{arm}.jsonl", "w", encoding="utf-8") for arm in arms}
    from concurrent.futures import ThreadPoolExecutor
    pool = ThreadPoolExecutor(int(__import__("os").environ.get("LP_WORKERS", "16")))

    def answer(rec, ctx, question):
        numbered = "\n\n".join(f"[{i+1}] {p}" for i, p in enumerate(ctx))
        ans, meta = llm([{"role": "system", "content": PROMPT},
                         {"role": "user", "content": f"Passages:\n{numbered}\n\nQuestion: {question}"}])
        rec.update(answer=ans, **meta)
        return rec

    batch = []   # retrieval runs in order; LLM calls for a batch of questions run in parallel, then are written in order

    def flush():
        futs = [(arm, pool.submit(answer, rec, ctx, qq) if job else None, rec) for arm, rec, ctx, qq, job in batch]
        for arm, fu, rec in futs:
            outs[arm].write(json.dumps(fu.result() if fu else rec) + "\n"); outs[arm].flush()
        batch.clear()

    for n, q in enumerate(qs):
        chunks, gold = rows[q["set_id"]]["chunks"], gold_ids(q)
        for arm in arms:
            t0 = time.perf_counter()
            rec = {"qid": q["qid"], "type": q["question_type"], "arm": arm}
            if arm == "graph":
                r = eng.ask(q["question"], drug_hint=q["drug_name"], as_of=v1_date[q["set_id"]], answer=False)
                ctx = r.get("context", [])
                rec.update(verdict=r["verdict"], trace={k: v for k, v in r["trace"].items() if k != "passages"})
            else:
                _, ctx = rag.retrieve(q)
                rec["verdict"] = "answer"
            rec["retrieval_s"] = round(time.perf_counter() - t0, 3)
            hit = chunk_hits(ctx, chunks)
            rec.update(gold=sorted(gold), hit=sorted(hit & gold), n_ctx=len(ctx))
            if rec["verdict"] == "label_silent":
                rec.update(answer="Information not found!", cost_usd=0.0, tok_in=0, tok_out=0, latency_s=rec["retrieval_s"])
            batch.append((arm, rec, ctx, q["question"], bool(llm and rec["verdict"] == "answer")))
        if len(batch) >= 400:
            flush()
        if n % 100 == 0:
            print(f"{n}/{len(qs)}", flush=True)
    flush()
    print("wrote", run)


if __name__ == "__main__":
    main()
