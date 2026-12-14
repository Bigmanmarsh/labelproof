"""Record the live engine's answers to every example on the site into public/saved.json.

The page falls back to these (and says so) when the engine host is asleep or down. Run against a running
engine:  python scripts/record_examples.py http://localhost:8000
Keys match the page's api() calls exactly: path (+ " " + JSON body for POST).
"""
import json, sys, urllib.parse, urllib.request
from pathlib import Path

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000").rstrip("/")
OUT = Path(__file__).resolve().parents[1] / "public" / "saved.json"
enc = lambda s: urllib.parse.quote(s, safe="-_.!~*'()")
saved = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}


def call(path, body=None):
    key = path + (" " + json.dumps(body, separators=(",", ":"), ensure_ascii=False) if body is not None else "")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        out = json.load(r)
    saved[key] = out
    OUT.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
    print("saved", key[:90])
    return out


ASK = ["Is orlistat contraindicated in pregnancy?", "Can Invokamet cause lactic acidosis?",
       "What is the INR cutoff for starting orlistat in patients with G6PD deficiency?", "How should Uptravi be stored?"]
for q in ASK:
    r = call("/api/ask", {"question": q, "as_of": None})
    d = (r.get("trace") or {}).get("drug")
    if d:
        call("/api/changes?drug=" + enc(d))
for meds in ["Paxlovid, digoxin, cyclosporine", "fluoxetine, carbamazepine, diazepam", "orlistat, cyclosporine, phenytoin"]:
    call("/api/check-meds", {"drugs": [m.strip() for m in meds.split(",")]})
for name in ["orlistat", "Invokamet", "Uptravi", "Venclexta"]:
    ds = call("/api/drugs?q=" + enc(name))
    if not ds:
        continue
    d = ds[0]["id"]
    vs = call("/api/changes?drug=" + enc(d))
    secs = list(dict.fromkeys(c["section"] for v in vs for c in v["changes"]))
    if secs and len(vs) > 1:
        call(f"/api/compare?drug={enc(d)}&section={enc(secs[0])}")
for n in ["Plavix", "dutasteride", "Pradaxa", "orlistat"]:
    call("/api/donate?drug=" + enc(n))
call("/api/health")
print(len(saved), "answers in", OUT)
