"""Build the full LabelProof graph: 700 FDA labels (benchmark text) + 2026 versions of changed labels.
Labels are loaded in slices (--start/--count) so a local Kuzu build can restart the process to free memory;
already-loaded versions are skipped."""
import argparse, sys, time
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
from labelproof import labels, graph as G
ap = argparse.ArgumentParser(); ap.add_argument("--start", type=int, default=0); ap.add_argument("--count", type=int, default=10**6)
ap.add_argument("path", nargs="?"); ap.add_argument("--shard", type=int)
a = ap.parse_args()
vs = labels.load()
if a.shard is not None:  # local Kuzu shard
    keys = [k for k in sorted(vs) if G.shard_of(k, list(vs)) == a.shard]
    g = G.open_graph(G.shard_paths()[a.shard])
else:
    keys = sorted(vs)[a.start:a.start + a.count]
    g = G.open_graph(a.path)
t = time.time(); n = 0
def log(msg):
    global n; n += 1
    if n % 25 == 0: print(f"{n} versions, {time.time()-t:.0f}s, last {msg}", flush=True)
G.ingest(g, {k: vs[k] for k in keys}, log=log)
print("slice", a.start, "done", n, "versions in", round(time.time() - t), "s", flush=True)
g.close()
