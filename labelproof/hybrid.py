"""Within-version hybrid ranking: stemmed BM25 + MiniLM dense, z-score fused (the same formula as the
benchmark's strong-RAG baseline). The graph decides WHICH label version and sections; this ranks inside it."""
import hashlib, re
from pathlib import Path
import numpy as np

CACHE = Path(__file__).resolve().parents[1] / "bench" / "cache"
SW = set("a an the of in on for to and or with is are was were be by as at from that this it what which how does do can should".split())


class Hybrid:
    def __init__(self, label_chunks=None):
        import Stemmer
        from rank_bm25 import BM25Okapi
        st = Stemmer.Stemmer("english")
        self.tok = lambda s: [st.stemWord(w) for w in re.findall(r"[a-z0-9]+", s.lower()) if w not in SW]
        self.BM25, self._emb, self.mem = BM25Okapi, None, {}
        self.label_chunks = label_chunks or {}   # set_id -> benchmark chunks (reuses the baseline's cached vectors)
        (CACHE / "minilm_lv").mkdir(parents=True, exist_ok=True)

    @property
    def emb(self):
        if self._emb is None:
            from fastembed import TextEmbedding
            self._emb = TextEmbedding("sentence-transformers/all-MiniLM-L6-v2")
        return self._emb

    def _vectors(self, key, texts, set_id=None):
        if set_id and (CACHE / "minilm" / f"{set_id}.npy").exists():
            E = np.load(CACHE / "minilm" / f"{set_id}.npy")
            idx = {t: i for i, t in enumerate(self.label_chunks.get(set_id, []))}
            if all(t in idx for t in texts):
                return E[[idx[t] for t in texts]]
        f = CACHE / "minilm_lv" / (hashlib.sha1((key + "|" + str(len(texts))).encode()).hexdigest() + ".npy")
        if f.exists():
            return np.load(f)
        E = np.array(list(self.emb.embed(texts, batch_size=32)), dtype=np.float32)
        np.save(f, E)
        return E

    def index(self, key, texts, set_id=None):
        if key not in self.mem:
            if len(self.mem) > 64: self.mem.clear()
            self.mem[key] = (self._vectors(key, texts, set_id), self.BM25([self.tok(t) or ["_"] for t in texts]))
        return self.mem[key]

    def scores(self, key, texts, question, set_id=None):
        if not texts: return np.zeros(0)
        E, bm = self.index(key, texts, set_id)
        qv = np.array(list(self.emb.embed([question])), dtype=np.float32)[0]
        z = lambda v: (v - v.mean()) / (v.std() + 1e-9)
        return z(np.asarray(bm.get_scores(self.tok(question)))) + z(E @ qv)
