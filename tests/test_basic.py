import json
from labelproof import labels
from labelproof.labels import parse_recent_changes
from labelproof.split import derive, SPLITS


def test_split_is_frozen_and_leak_free():
    dev, test, dev_labels, audit = derive(labels.ROOT / "data/fdarx/FDARxBench-main/data")
    assert (SPLITS / "test_qids.txt").read_text().split() == test
    assert not set(dev) & set(test)
    assert audit["classes"]["in_test"] == audit["classes"]["total"]
    assert audit["distances_vs_full_benchmark"]["worst"] < 0.03


def test_recent_major_changes_parser():
    out = parse_recent_changes(["CONTRAINDICATIONS ( 4 ) Pregnancy ( 4 ) Removed 9/2026"])
    assert {"what": "Pregnancy", "sections": ["4"], "removed": True, "date": "2026-09"} in out


def test_orlistat_has_two_versions():
    sid = next(json.loads(l)["set_id"] for l in open(labels.FDARX, encoding="utf-8") if json.loads(l)["drug_name"].upper() == "ORLISTAT")
    vs = labels.load({sid})[sid]
    assert [v.source for v in vs] == ["fdarxbench", "openfda"] and vs[1].effective.isoformat() == "2026-09-30"


def test_official_sections_fix_old_labels():
    """Old labels lost their headings; passages are re-tagged from the frozen openFDA section fields."""
    from labelproof import labels
    v = next(vs[0] for vs in labels.load().values() if vs[0].drug_name.startswith("ACETAMINOPHEN with CODEINE"))
    ind = [c for c in v.sections.get("1", []) if "indicated for the relief" in c]
    assert ind, "indication passage should sit in section 1, not section 0"
