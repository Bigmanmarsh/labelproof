"""Freeze the official openFDA section fields for every label whose benchmark text lost its
section headings (passages all landed in section 0). Used ONLY to tag each benchmark passage
with its official section; passage text is never changed. Output: snapshot/openfda_sections_2026-12-14.json
"""
import json, sys, time, urllib.request, urllib.parse
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from labelproof.labels import FDARX, section_of_chunks

OUT = Path(__file__).resolve().parents[1] / "snapshot/openfda_sections_2026-12-14.json"
need = []
for l in open(FDARX, encoding="utf-8"):
    r = json.loads(l)
    s = section_of_chunks(r["chunks"])
    if r["set_id"] and s.count("0") > 1:
        need.append(r["set_id"])
have = json.load(open(OUT)) if OUT.exists() else {}
print(len(need), "labels to fetch;", len(have), "cached")
for i, sid in enumerate(need):
    if sid in have:
        continue
    url = "https://api.fda.gov/drug/label.json?" + urllib.parse.urlencode({"search": f'set_id:"{sid}"', "limit": 1})
    for t in range(3):
        try:
            res = json.load(urllib.request.urlopen(url, timeout=30))["results"][0]
            have[sid] = {k: v for k, v in res.items() if isinstance(v, list) and v and isinstance(v[0], str)
                         and not k.endswith("_table") and k not in ("spl_product_data_elements",)}
            break
        except urllib.error.HTTPError as e:
            if e.code == 404:
                have[sid] = {}; break
            time.sleep(2)
        except Exception:
            time.sleep(2)
    time.sleep(0.3)
    if i % 25 == 0:
        print(i, flush=True); json.dump(have, open(OUT, "w"))
json.dump(have, open(OUT, "w"), sort_keys=True)
print("done", len(have), "empty:", sum(1 for v in have.values() if not v))
