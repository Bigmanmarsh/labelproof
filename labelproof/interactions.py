"""Cross-label interaction links: Drug -INTERACTS_WITH-> Drug, read from each label's own
Drug Interactions / Contraindications / Warnings text (current version), with the quote as evidence.
Deterministic: a link exists only where the label text names the other drug or its ingredient."""
import re
from .labels import load, names

SECS = {"7", "4", "5", "0"}


def sentences(t):
    return [s.strip() for s in re.split(r"(?<=[.;])\s+", t) if 20 < len(s.strip()) < 600]


def build_facts(versions_by_label):
    current = {sid: vs[-1] for sid, vs in versions_by_label.items()}
    # name -> drug_id (drug names + active ingredients), only distinctive names
    index = {}
    for sid, v in current.items():
        al, of = names(sid)
        for n in [v.drug_name] + al + of.get("substance_name", []):
            n = n.strip().lower()
            if len(n) >= 6 and not n.startswith(("sodium", "calcium", "potassium", "magnesium")):
                index.setdefault(n, set()).add(v.drug_id)
    pat = re.compile(r"\b(" + "|".join(sorted(map(re.escape, index), key=len, reverse=True)) + r")\b", re.I)
    rels, seen = [], set()
    for sid, v in current.items():
        for num in SECS & set(v.sections):
            for s in sentences(" ".join(v.sections[num])):
                for m in pat.finditer(s):
                    for other in index[m.group(1).lower()]:
                        if other == v.drug_id or (v.drug_id, other) in seen:
                            continue
                        seen.add((v.drug_id, other))
                        rels.append({"from_entity": f"drug:{v.drug_id}", "type": "INTERACTS_WITH",
                                     "to_entity": f"drug:{other}",
                                     "properties": {"section": num, "quote": s[:400], "mentions": m.group(1),
                                                    "label_effective": v.effective.isoformat()},
                                     "evidence": [{"quote": s[:200], "source_id": f"label:{v.vid}"}]})
    return {"entities": [], "relations": rels}


DEFERRAL = __import__("pathlib").Path(__file__).resolve().parents[1] / "snapshot/aabb_medication_deferral_v4.json"


def deferral_text_and_facts(versions_by_label):
    """AABB blood-donor medication deferral list as a SelfGraph source + Drug -DEFERS_DONATION-> DeferralRule links.
    A drug links to a rule when its name, brand/generic alias or active ingredient matches the list."""
    import json
    d = json.loads(DEFERRAL.read_text())
    lines = [d["source"], d["notice"]]
    ents, rels = [], []
    for i, r in enumerate(d["rules"]):
        line = f"{r['group']}: {', '.join(r['brands'] + r['generic']) or 'any such medication'}: wait {r['wait']}."
        lines.append(line)
        rid = f"deferralrule:aabb-v4-{i}"
        ents.append({"id": rid, "type": "DeferralRule", "name": line[:120],
                     "properties": {"wait": r["wait"], "group": r["group"], "check_source": bool(r.get("check_source")),
                                    "source": d["source"], "url": d["url"]}})
        keys = {k.lower() for k in r["generic"] + r["brands"]}
        for sid, vs in versions_by_label.items():
            v = vs[-1]
            al, of = names(sid)
            cand = {v.drug_name.lower(), *[a.lower() for a in al], *[s.lower() for s in of.get("substance_name", [])]}
            if any(k in c for k in keys for c in cand):
                rels.append({"from_entity": f"drug:{v.drug_id}", "type": "DEFERS_DONATION", "to_entity": rid,
                             "properties": {"wait": r["wait"]}, "evidence": [{"quote": line[:200]}]})
    return "\n".join(lines), {"entities": ents, "relations": rels}
