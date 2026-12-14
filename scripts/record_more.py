"""Record a few hundred real answers from the live engine into public/saved.json, the site's last fallback.

Covers: "what changed" for all 159 labels that changed in 2026 (lookup, versions, before/after), two common
questions per changed medicine, every medicine on the blood-donor list (generic and brand), and common medicine
lists. Run against a live engine (best: the backup, so the main one stays free for visitors):
    python scripts/record_more.py https://bigmanmarsh-labelproof-backup.hf.space/lp
Keys match the page's api() calls; the page looks them up case-insensitively.
"""
import json, sys, time, urllib.parse, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
BASE = sys.argv[1].rstrip("/")
OUT = ROOT / "public" / "saved.json"
enc = lambda s: urllib.parse.quote(s, safe="-_.!~*'()")
saved = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
done = {k.lower() for k in saved}
n_ok = n_fail = 0


def call(path, body=None):
    global n_ok, n_fail
    key = path + (" " + json.dumps(body, separators=(",", ":"), ensure_ascii=False) if body is not None else "")
    if key.lower() in done:
        return next(v for k, v in saved.items() if k.lower() == key.lower())
    for attempt in range(3):
        try:
            req = urllib.request.Request(BASE + path, json.dumps(body).encode() if body is not None else None,
                                         {"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=300) as r:
                out = json.load(r)
            saved[key] = out
            done.add(key.lower())
            n_ok += 1
            if n_ok % 20 == 0:
                OUT.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
                print(f"{n_ok} saved, {n_fail} failed, last: {key[:80]}", flush=True)
            return out
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(20)
                continue
            n_fail += 1
            return None
        except Exception:
            time.sleep(5)
    n_fail += 1
    return None


from labelproof import labels  # noqa: E402

changed = json.loads((ROOT / "data_changed_labels.json").read_text())
names = sorted({v[-1].drug_name for sid, v in labels.load(set(changed)).items()})
print(len(names), "changed medicines", flush=True)

for name in names:                                   # What changed tab: exactly the page's three calls
    for typed in {name, name.lower()}:
        ds = call("/api/drugs?q=" + enc(typed))
    if not ds:
        continue
    d = ds[0]["id"]
    vs = call("/api/changes?drug=" + enc(d)) or []
    secs = list(dict.fromkeys(c["section"] for v in vs for c in v["changes"]))
    if secs and len(vs) > 1:
        call(f"/api/compare?drug={enc(d)}&section={enc(secs[0])}")

donate = json.loads((ROOT / "snapshot/aabb_medication_deferral_v4.json").read_text())["rules"]
for r in donate:                                     # Blood donation tab
    for n in r.get("generic", []) + r.get("brands", []):
        call("/api/donate?drug=" + enc(n))
for n in names:
    call("/api/donate?drug=" + enc(n))

COMBOS = ["warfarin, aspirin", "warfarin, ibuprofen", "lisinopril, spironolactone", "simvastatin, amiodarone",
          "sertraline, tramadol", "fluoxetine, tramadol", "clopidogrel, omeprazole", "metformin, furosemide",
          "digoxin, amiodarone", "Paxlovid, atorvastatin", "Paxlovid, tacrolimus", "methotrexate, trimethoprim",
          "lithium, ibuprofen", "carbamazepine, oral contraceptives", "sildenafil, nitroglycerin",
          "ciprofloxacin, tizanidine", "allopurinol, azathioprine", "clarithromycin, colchicine"]
for c in COMBOS:                                     # Check my medicines tab
    call("/api/check-meds", {"drugs": [x.strip() for x in c.split(",")]})

for name in names:                                   # Ask tab: two common questions per changed medicine
    for q in (f"What changed on the {name} label?", f"Is {name} safe in pregnancy?"):
        call("/api/ask", {"question": q, "as_of": None})

OUT.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
print(f"done: {len(saved)} answers in {OUT} ({n_ok} new, {n_fail} failed)", flush=True)
