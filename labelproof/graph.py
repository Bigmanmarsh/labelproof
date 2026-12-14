"""Build the LabelProof graph in SelfGraph (Kuzu locally, HydraDB in production).

Shape (all facts carry evidence quotes from the label text, which SelfGraph stores as the source):
  Drug -HAS_LABEL-> LabelVersion        (max 1 current: a newer version supersedes the old, by event_time)
  LabelVersion -HAS_SECTION-> <section type> (e.g. Contraindications), one node per section per version
  LabelVersion -CHANGED-> <section type>   (from the label's own "Recent Major Changes", dated)
  Drug -IN_CLASS-> DrugClass, Drug -CONTAINS-> Ingredient
Section types carry the ontology as schema synonyms, so plain words ("kidney", "pregnant",
"side effects") map to label sections for retrieve() and check_answerable().
"""
import os
from selfgraph import KuzuStore, Schema, SyncSelfGraph, entity_id
from .labels import SECTION_NAMES, Version, names

SECTION_TYPES = {  # section number -> (entity type, synonyms = the ontology)
    "0": ("BoxedWarning", ["boxed warning", "black box", "most serious warning"]),
    "1": ("Indications", ["indication", "used for", "used to treat", "what is it for", "approved for", "uses"]),
    "2": ("Dosage", ["dose", "dosing", "how much", "how often", "how to take", "missed dose", "directions", "titration"]),
    "3": ("DosageForms", ["strength", "tablet", "capsule", "injection", "formulation", "mg"]),
    "4": ("Contraindications", ["contraindicated", "should not take", "must not use", "do not use", "not be used"]),
    "5": ("Warnings", ["warning", "precaution", "risk", "monitor", "caution", "stop use", "ask a doctor"]),
    "6": ("AdverseReactions", ["side effect", "adverse reaction", "adverse event", "reaction", "incidence"]),
    "7": ("DrugInteractions", ["interaction", "interact", "take with", "together with", "coadministration", "concomitant", "inhibitor", "inducer"]),
    "8": ("SpecificPopulations", ["pregnancy", "pregnant", "breastfeeding", "lactation", "nursing", "children", "pediatric", "elderly", "geriatric", "kidney", "renal impairment", "liver", "hepatic impairment"]),
    "9": ("AbuseDependence", ["abuse", "dependence", "addiction", "misuse", "controlled substance"]),
    "10": ("Overdosage", ["overdose", "too much", "keep out of reach"]),
    "11": ("Description", ["ingredient", "inactive ingredient", "chemical", "formula", "excipient"]),
    "12": ("ClinicalPharmacology", ["mechanism", "pharmacokinetics", "half-life", "absorption", "metabolism", "food effect", "clearance", "cyp"]),
    "13": ("NonclinicalToxicology", ["carcinogenicity", "mutagenicity", "fertility", "animal studies"]),
    "14": ("ClinicalStudies", ["clinical trial", "study", "efficacy", "placebo"]),
    "15": ("References", ["reference"]),
    "16": ("HowSupplied", ["storage", "store", "how supplied", "package", "ndc", "temperature"]),
    "17": ("PatientCounseling", ["counseling", "patient information", "tell your doctor"]),
}

SCHEMA = Schema(
    entities=[{"name": "Drug", "aliases": ["medicine", "medication"]},
              {"name": "LabelVersion", "synonyms": ["label version", "revision"]},
              {"name": "DrugClass"}, {"name": "Ingredient"}, {"name": "LabelSection"},
              {"name": "DeferralRule", "synonyms": ["donate blood", "blood donation", "blood donor", "give blood", "deferral"]}]
    + [{"name": t, "parent": "LabelSection", "synonyms": syn,
        "description": SECTION_NAMES[n]} for n, (t, syn) in SECTION_TYPES.items()],
    relations=[{"type": "HAS_LABEL", "from": {"types": ["Drug"], "max_count": 1}, "to": {"types": ["LabelVersion"]}},
               {"type": "HAS_SECTION", "from": {"types": ["LabelVersion"]}, "to": {"types": ["LabelSection"]}},
               {"type": "CHANGED", "from": {"types": ["LabelVersion"]}, "to": {"types": ["LabelSection"]}},
               {"type": "IN_CLASS", "from": {"types": ["Drug"]}, "to": {"types": ["DrugClass"]}},
               {"type": "CONTAINS", "from": {"types": ["Drug"]}, "to": {"types": ["Ingredient"]}},
               {"type": "DEFERS_DONATION", "from": {"types": ["Drug"]}, "to": {"types": ["DeferralRule"]}},
               {"type": "INTERACTS_WITH", "from": {"types": ["Drug"]}, "to": {"types": ["Drug", "DrugClass", "Ingredient"]}}],
)


def open_graph(path=None, namespace="labels", **kw) -> SyncSelfGraph:
    if os.environ.get("HYDRA_URI"):  # production: HydraDB 0.5.0 over Bolt, token read from a private file
        from selfgraph import HydraDBStore
        tok_file = os.environ.get("HYDRA_TOKEN_FILE")
        token = open(tok_file).read().strip() if tok_file else os.environ.get("HYDRA_TOKEN")
        store = HydraDBStore(os.environ["HYDRA_URI"], auth=token)
        return SyncSelfGraph(store, namespace=namespace, schema=SCHEMA, contradiction="supersede",
                             extraction="regex", **kw)
    store = KuzuStore(path or str(__import__("pathlib").Path(__file__).resolve().parents[1] / "graph.kuzu"),
                      buffer_pool_size=int(os.environ.get("KUZU_POOL_MB", "2048")) << 20)
    return SyncSelfGraph(store, namespace=namespace, schema=SCHEMA, contradiction="supersede",
                         extraction="regex", **kw)


def _quote(chunk: str) -> str:
    """A short verbatim quote from the start of a chunk, so the section links to every one of its passages."""
    line = next((l.strip() for l in chunk.split("\n") if len(l.strip()) > 20), chunk.strip())
    return line[:120]


SHARDS = int(os.environ.get("LP_SHARDS", "4"))


def graph_dir():
    return __import__("pathlib").Path(os.environ.get("LP_GRAPH_DIR") or __import__("pathlib").Path(__file__).resolve().parents[1])


def shard_paths():
    base = graph_dir()
    return [str(base / f"graph_s{i}.kuzu") for i in range(SHARDS)]


def open_graphs(**kw):
    """All graphs the app reads: one HydraDB graph in production, or local Kuzu shards."""
    if os.environ.get("HYDRA_URI"):
        return [open_graph(**kw)]
    return [open_graph(p, **kw) for p in shard_paths()]


def open_ontology():
    """The schema ontology alone (types, synonyms, definitions) in its own namespace. check_answerable here routes
    a question to label-section types in ~50 ms; on the full graph it takes ~2.5 s and common words match data nodes."""
    path = str(graph_dir() / "ontology.kuzu")
    g = open_graph(path, namespace="ontology")
    if not g.entities.get("drug:_schema_probe"):
        g.insert.facts({"entities": [{"id": "drug:_schema_probe", "type": "Drug", "name": "schema probe"}], "relations": []})
    return g


def shard_of(set_id: str, all_ids: list[str]) -> int:
    """Labels are split into contiguous shards by sorted set_id (local Kuzu only)."""
    return min(sorted(all_ids).index(set_id) * SHARDS // len(all_ids), SHARDS - 1)


def version_facts(v: Version, aliases, of) -> dict:
    drug = f"drug:{v.drug_id}"
    lv = f"labelversion:{v.drug_id}-{v.effective.isoformat()}"
    ents = [{"id": drug, "type": "Drug", "name": v.drug_name, "aliases": aliases,
             "properties": {"set_id": v.set_id}},
            {"id": lv, "type": "LabelVersion", "name": f"{v.drug_name} label {v.effective.isoformat()}",
             "properties": {"effective": v.effective.isoformat(), "source": v.source}}]
    rels = [{"from_entity": drug, "type": "HAS_LABEL", "to_entity": lv,
             "properties": {"effective": v.effective.isoformat()},
             "evidence": [{"quote": f"## 1 {SECTION_NAMES['1']}"}] if "1" in v.sections else []}]
    for num, chunks in v.sections.items():
        t = SECTION_TYPES.get(num, ("LabelSection", []))[0]
        sid = f"{t.lower()}:{v.drug_id}-{v.effective.isoformat()}"
        ents.append({"id": sid, "type": t, "name": f"{v.drug_name} {SECTION_NAMES.get(num, 'Other')} ({v.effective.isoformat()})",
                     "properties": {"section": num, "passages": len(chunks)}})
        quotes = [f"## {num} {SECTION_NAMES.get(num, 'Other')}"] + [_quote(c) for c in chunks]
        rels.append({"from_entity": lv, "type": "HAS_SECTION", "to_entity": sid,
                     "evidence": [{"quote": q} for q in dict.fromkeys(q for q in quotes if q)]})
    for ch in v.recent_changes:
        for num in ch["sections"]:
            if num in v.sections:
                t = SECTION_TYPES.get(num, ("LabelSection", []))[0]
                rels.append({"from_entity": lv, "type": "CHANGED", "to_entity": f"{t.lower()}:{v.drug_id}-{v.effective.isoformat()}",
                             "properties": {"what": ch["what"], "removed": ch["removed"], "date": ch["date"]}})
    for c in of.get("pharm_class_epc", []):
        c = c.replace(" [EPC]", "")
        ents.append({"type": "DrugClass", "name": c})
        rels.append({"from_entity": drug, "type": "IN_CLASS", "to_entity": entity_id("DrugClass", c)})
    for s in of.get("substance_name", []):
        ents.append({"type": "Ingredient", "name": s})
        rels.append({"from_entity": drug, "type": "CONTAINS", "to_entity": entity_id("Ingredient", s)})
    return {"entities": ents, "relations": rels}


def ingest(graph: SyncSelfGraph, versions_by_label: dict, log=print):
    for sid, versions in versions_by_label.items():
        aliases, of = names(sid)
        for v in versions:  # oldest first, so the newer HAS_LABEL supersedes by event_time
            if graph.entities.get(f"labelversion:{v.drug_id}-{v.effective.isoformat()}"):
                continue  # already loaded (resumable build)
            res = graph.insert.text(v.markdown(), source_id=f"label:{v.vid}", event_time=v.effective.isoformat(),
                                    chunking="markdown", metadata={"drug": v.drug_name, "source": v.source},
                                    facts=version_facts(v, aliases, of))
            log(f"{v.vid}: {len(res.warnings)} warnings" + (f" e.g. {res.warnings[0].code}" if res.warnings else ""))
