"""Add cross-label INTERACTS_WITH and blood-donation DEFERS_DONATION links to the built graph(s)."""
import os, sys, time
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
from labelproof import labels, graph as G
from labelproof.interactions import build_facts, deferral_text_and_facts
t = time.time(); vs = labels.load(); facts = build_facts(vs)
text, dfacts = deferral_text_and_facts(vs)
ids = list(vs); drug_shard = {f"drug:{v[-1].drug_id}": (0 if os.environ.get("HYDRA_URI") else G.shard_of(sid, ids)) for sid, v in vs.items()}
graphs = G.open_graphs()
for i, g in enumerate(graphs):
    mine = [r for r in facts["relations"] if drug_shard.get(r["from_entity"]) == i]
    for j in range(0, len(mine), 300):
        g.insert.facts({"entities": [], "relations": mine[j:j + 300]}, source_id="interactions", placeholders=True)
    dmine = {"entities": dfacts["entities"], "relations": [r for r in dfacts["relations"] if drug_shard.get(r["from_entity"]) == i]}
    g.insert.text(text, source_id="aabb-medication-deferral-v4", facts=dmine)
    print("graph", i, "interactions", len(mine), "donation links", len(dmine["relations"]), flush=True)
print("done in", round(time.time() - t), "s")
