"""Download FDARxBench at a pinned commit and check it against the hashes frozen in splits/SHA256SUMS."""
import hashlib, io, sys, urllib.request, zipfile
from pathlib import Path
COMMIT = "019785d2802c4ceec583e4d4b82b902d7a8f9910"   # xiongbetty/FDARxBench main, 27 May 2026
ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "data/fdarx"
url = f"https://github.com/xiongbetty/FDARxBench/archive/{COMMIT}.zip"
if not (DEST / "FDARxBench-main/data/qa/qa.jsonl").exists():
    print("downloading", url)
    z = zipfile.ZipFile(io.BytesIO(urllib.request.urlopen(url, timeout=300).read()))
    for n in z.namelist():
        if "/data/" in n and not n.endswith("/"):
            out = DEST / "FDARxBench-main" / n.split("/", 1)[1]
            out.parent.mkdir(parents=True, exist_ok=True); out.write_bytes(z.read(n))
sums = dict(l.split("  ")[::-1] for l in (ROOT / "splits/SHA256SUMS").read_text().splitlines() if l)
bad = []
for f in ("labels/labels.jsonl", "qa/qa.jsonl"):
    h = hashlib.sha256((DEST / "FDARxBench-main/data" / f).read_bytes()).hexdigest()
    if sums.get(f"data/{f}") != h: bad.append(f)
print("data OK" if not bad else f"HASH MISMATCH: {bad}"); sys.exit(1 if bad else 0)
