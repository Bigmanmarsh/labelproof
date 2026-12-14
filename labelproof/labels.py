"""Load FDA drug labels in two versions and turn each into section-headed markdown.

v1 = the FDARxBench snapshot text (the benchmark's own documents, unchanged).
v2 = the current openFDA label for the same set_id, used only when it is newer and
     really differs (product feature "what changed"; never used for the benchmark).
"""
import json, re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

ROOT = Path(__import__("os").environ.get("LP_ROOT") or Path(__file__).resolve().parents[1])  # repo root
FDARX = ROOT / "data/fdarx/FDARxBench-main/data/labels/labels.jsonl"
OPENFDA = Path(__file__).resolve().parents[1] / "snapshot/openfda_2026-12-14.json"  # frozen openFDA pull, 14 Dec 2026
CHANGED = Path(__file__).resolve().parents[1] / "data_changed_labels.json"  # labels with real 2026 text changes

HEAD = re.compile(r"^\s*(\d{1,2})((?:\.\d+)*)\s+(.+)$")
SECTION_NAMES = {
    "1": "Indications and Usage", "2": "Dosage and Administration", "3": "Dosage Forms and Strengths",
    "4": "Contraindications", "5": "Warnings and Precautions", "6": "Adverse Reactions",
    "7": "Drug Interactions", "8": "Use in Specific Populations", "9": "Drug Abuse and Dependence",
    "10": "Overdosage", "11": "Description", "12": "Clinical Pharmacology", "13": "Nonclinical Toxicology",
    "14": "Clinical Studies", "15": "References", "16": "How Supplied", "17": "Patient Counseling",
}
OTC_HEAD = {"uses": "1", "purpose": "1", "directions": "2", "do not use": "4", "warnings": "5",
            "ask a doctor": "5", "stop use": "5", "when using": "5", "pregnan": "8", "keep out of reach": "10",
            "other information": "16", "inactive ingredients": "11", "active ingredient": "11"}
# openFDA field -> section number
FIELD_SEC = {"boxed_warning": "0", "indications_and_usage": "1", "dosage_and_administration": "2",
             "dosage_forms_and_strengths": "3", "contraindications": "4", "warnings_and_cautions": "5",
             "warnings": "5", "precautions": "5", "adverse_reactions": "6", "drug_interactions": "7",
             "use_in_specific_populations": "8", "pregnancy": "8", "pediatric_use": "8", "geriatric_use": "8",
             "nursing_mothers": "8", "lactation": "8", "drug_abuse_and_dependence": "9", "overdosage": "10",
             "description": "11", "clinical_pharmacology": "12", "mechanism_of_action": "12",
             "pharmacodynamics": "12", "pharmacokinetics": "12", "nonclinical_toxicology": "13",
             "clinical_studies": "14", "how_supplied": "16", "storage_and_handling": "16",
             "information_for_patients": "17", "purpose": "1", "do_not_use": "4", "ask_doctor": "5",
             "stop_use": "5", "when_using": "5", "keep_out_of_reach_of_children": "10",
             "active_ingredient": "11", "inactive_ingredient": "11", "other_safety_information": "16"}
SECTION_NAMES["0"] = "Boxed Warning"
# older-format openFDA fields (pre-2006 labels) -> section number
FIELD_SEC.update({"general_precautions": "5", "laboratory_tests": "5", "ask_doctor_or_pharmacist": "5",
                  "carcinogenesis_and_mutagenesis_and_impairment_of_fertility": "13",
                  "animal_pharmacology_and_or_toxicology": "13", "teratogenic_effects": "8",
                  "nonteratogenic_effects": "8", "labor_and_delivery": "8", "pregnancy_or_breast_feeding": "8",
                  "drug_and_or_laboratory_test_interactions": "7", "controlled_substance": "9", "abuse": "9",
                  "dependence": "9", "references": "15", "microbiology": "12", "pharmacogenomics": "12",
                  "spl_medguide": "17", "spl_patient_package_insert": "17", "patient_medication_information": "17",
                  "instructions_for_use": "17", "questions": "16"})
OFDA_SECS = Path(__file__).resolve().parents[1] / "snapshot/openfda_sections_2026-12-14.json"
_W = re.compile(r"[a-z0-9]+")


def _grams(t, n=5):
    w = _W.findall(t.lower())
    return {tuple(w[i:i + n]) for i in range(max(1, len(w) - n + 1))}


def split_passages(text, size=400):
    """openFDA gives one long string per field; cut it into benchmark-sized passages (median ~370 chars)
    on sentence ends, so both versions are retrieved in the same units."""
    out, cur = [], ""
    for sent in re.split(r"(?<=[.;:])\s+", text.strip()):
        if cur and len(cur) + len(sent) > size:
            out.append(cur); cur = sent
        else:
            cur = f"{cur} {sent}".strip()
    if cur:
        out.append(cur)
    return out


def official_sections(chunks, secs_of, fields):
    """Old labels lost their headings in the benchmark text, so every passage lands in section 0.
    Tag each such passage with the official openFDA section whose text it overlaps most (>= 50% of its
    5-word shingles). Passage text and order are never changed; unmatched passages stay in section 0."""
    if not fields:
        return secs_of
    fg = {}
    for k, v in fields.items():
        num = FIELD_SEC.get(k)
        if num:
            fg.setdefault(num, set()).update(_grams(" ".join(v)))
    out = list(secs_of)
    for i, (c, s) in enumerate(zip(chunks, secs_of)):
        if s != "0":
            continue
        g = _grams(c)
        best, num = max(((len(g & G) / max(1, len(g)), n) for n, G in fg.items()), default=(0, "0"))
        if best >= 0.5:
            out[i] = num
    return out


@dataclass
class Version:
    drug_id: str
    set_id: str
    drug_name: str
    effective: date
    source: str                      # "fdarxbench" | "openfda"
    sections: dict[str, list[str]]   # section number -> chunk texts (benchmark chunk order kept)
    chunk_section: list[str] = field(default_factory=list)  # v1 only: section of each benchmark chunk
    recent_changes: list[dict] = field(default_factory=list)

    @property
    def vid(self):
        return f"{self.drug_id}@{self.effective.isoformat()}"

    def markdown(self) -> str:
        parts = [f"# {self.drug_name} (label effective {self.effective.isoformat()})"]
        for num in sorted(self.sections, key=lambda s: int(s)):
            parts.append(f"## {num} {SECTION_NAMES.get(num, 'Other')}")
            parts += self.sections[num]
        return "\n\n".join(parts)


def section_of_chunks(chunks):
    cur, out = "0", []
    for c in chunks:
        m = HEAD.match(c.split("\n", 1)[0])
        if m and m.group(1) in SECTION_NAMES:
            cur = m.group(1)
        else:
            low = c.lower()[:40]
            for k, v in OTC_HEAD.items():
                if low.startswith(k):
                    cur = v
                    break
        out.append(cur)
    return out


def _revised(raw: str):
    m = re.findall(r"Revised:?\s*(\d{1,2})/(\d{4})", raw)
    if m:
        mo, yr = m[-1]
        return date(int(yr), max(1, min(12, int(mo))), 1)
    return None


def parse_recent_changes(rmc: list[str]) -> list[dict]:
    """'Contraindications ( 4 ) Pregnancy ( 4 ) Removed 9/2026 ...' -> [{section, text, date}]"""
    out = []
    for blob in rmc:
        for m in re.finditer(r"([A-Za-z][A-Za-z ,/&\-]+?)\s*\(\s*([\d\., ]+)\s*\)\s*(Removed\s*)?(\d{1,2})/(\d{4})", blob):
            secs = [s.strip().split(".")[0] for s in m.group(2).split(",") if s.strip()]
            out.append({"what": m.group(1).strip(), "sections": secs, "removed": bool(m.group(3)),
                        "date": f"{m.group(5)}-{int(m.group(4)):02d}"})
    return out


def load(only: set[str] | None = None):
    """Returns {set_id: [v1, (v2)]}, oldest first."""
    rows = {}
    for l in open(FDARX, encoding="utf-8"):
        r = json.loads(l)
        if only and r["set_id"] not in only:
            continue
        rows[r["set_id"]] = r
    cur = json.load(open(OPENFDA)) if OPENFDA.exists() else {}
    changed = set(json.load(open(CHANGED))) if CHANGED.exists() else set()
    offs = json.load(open(OFDA_SECS)) if OFDA_SECS.exists() and not __import__("os").environ.get("LP_NO_SECFIX") else {}
    out = {}
    for sid, r in rows.items():
        secs_of = official_sections(r["chunks"], section_of_chunks(r["chunks"]), offs.get(sid))
        sec = {}
        for c, s in zip(r["chunks"], secs_of):
            sec.setdefault(s, []).append(c)
        o = cur.get(sid)
        v2_date = date(int(o["effective_time"][:4]), int(o["effective_time"][4:6]), int(o["effective_time"][6:8])) if o else None
        v1_date = _revised(r["label_raw"]) or (date(2025, 12, 31) if not v2_date else min(v2_date, date(2025, 12, 31)))
        v1 = Version(r["drug_id"], sid, r["drug_name"], v1_date, "fdarxbench", sec, secs_of)
        out[sid] = [v1]
        if o and v2_date > v1_date and sid in changed:
            s2 = {}
            for k, v in o.items():
                num = FIELD_SEC.get(k)
                if num and isinstance(v, list) and v and isinstance(v[0], str):
                    s2.setdefault(num, []).extend(c for t in v for c in split_passages(t))
            v2 = Version(r["drug_id"], sid, r["drug_name"], v2_date, "openfda", s2,
                         recent_changes=parse_recent_changes(o.get("recent_major_changes", [])))
            out[sid].append(v2)
    return out


_CUR = None


def names(sid: str):
    """Brand and generic names from openFDA, for aliases."""
    global _CUR
    if _CUR is None:
        _CUR = json.load(open(OPENFDA)) if OPENFDA.exists() else {}
    cur = _CUR
    of = cur.get(sid, {}).get("openfda", {})
    return sorted({n.strip() for n in of.get("brand_name", []) + of.get("generic_name", []) if n.strip()}), of
