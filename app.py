"""LabelProof web app: FastAPI over the SelfGraph/HydraDB label graph."""
import json, os, time
from collections import defaultdict, deque
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from labelproof import graph as G, labels
from labelproof.hybrid import Hybrid
from labelproof.engine import Engine, changes_for, compare_section, check_meds, donate_check, change_feed, feed_query

ROOT = Path(__file__).resolve().parent
graphs = G.open_graphs()
try:
    from labelproof.llm import chat, provider
    provider()          # raises SystemExit when no key (OPENROUTER_API_KEY or NANOGPT_API_KEY) is set
    chat_fn = chat
except BaseException:
    chat_fn = None
engine = Engine(graphs, [json.loads(l)["label_raw"] for l in open(labels.FDARX, encoding="utf-8")], llm=chat_fn,
                ontology=G.open_ontology(), versions=(V := labels.load()), hybrid=Hybrid())
app = FastAPI(title="LabelProof", docs_url="/api/docs")
from fastapi.middleware.cors import CORSMiddleware
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET", "POST"], allow_headers=["Content-Type"])

HITS = defaultdict(deque)
LIMIT, WINDOW = int(os.environ.get("RATE_LIMIT", "30")), 60
SEEN_XFF = []
DAILY_CAP, DAY = int(os.environ.get("DAILY_CAP", "3000")), ["", 0]


@app.middleware("http")
async def rate_limit(request: Request, call_next):
    if request.url.path.startswith("/api/") and request.method == "POST":
        # The client's own X-Forwarded-For entries can be forged; the LAST entry is the one the host's proxy added.
        xff = [x.strip() for x in request.headers.get("x-forwarded-for", "").split(",") if x.strip()]
        ip = xff[-1] if xff else (request.client.host if request.client else "?")
        if len(SEEN_XFF) < 5: SEEN_XFF.append(len(xff)); print(f"[rate] x-forwarded-for entries: {len(xff)}", flush=True)
        q, now = HITS[ip], time.time()
        while q and now - q[0] > WINDOW: q.popleft()
        if len(q) >= LIMIT:
            return JSONResponse({"error": "Too many requests, try again in a minute."}, status_code=429)
        q.append(now)
        if request.url.path == "/api/ask":  # only questions reach the paid model, so only they count toward the daily cap
            day = time.strftime("%Y-%m-%d")
            if DAY[0] != day: DAY[:] = [day, 0]
            if DAY[1] >= DAILY_CAP:
                return JSONResponse({"error": "Today's free answer budget is used up; the examples still work."}, status_code=429)
            resp = await call_next(request)
            if resp.status_code == 200: DAY[1] += 1  # refused or invalid requests cost nothing and don't use the budget
            return resp
    return await call_next(request)


RECORD = os.environ.get("LP_RECORD")  # local only: save every API answer to public/saved.json (the page's offline fallback)
if RECORD:
    @app.middleware("http")
    async def record(request: Request, call_next):
        body = (await request.body()).decode() if request.method == "POST" else ""
        resp = await call_next(request)
        if request.url.path.startswith("/api/") and resp.status_code == 200:
            chunks = [c async for c in resp.body_iterator]
            raw = b"".join(chunks)
            key = request.url.path + (("?" + request.url.query) if request.url.query else "") + ((" " + body) if body else "")
            f = ROOT / "public" / "saved.json"
            d = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
            d[key] = json.loads(raw)
            f.write_text(json.dumps(d), encoding="utf-8")
            from starlette.responses import Response
            return Response(raw, status_code=200, media_type="application/json")
        return resp


class Ask(BaseModel):
    question: str = Field(min_length=3, max_length=400)
    as_of: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


class Meds(BaseModel):
    drugs: list[str] = Field(min_length=2, max_length=10)


@app.get("/api/health")
def health():
    # No whole-graph count here: on HydraDB it is slow, and the graph client takes one call at a time, so a count
    # would hold up every answer. Readiness is "the graph opened and the app started"; numbers come from the build.
    return {"ready": bool(graphs), "graphs": len(graphs), "llm": bool(chat_fn),
            "store": type(getattr(graphs[0], "store", None)).__name__ if graphs else None}


def _health_now():
    rs = [g.readiness() for g in graphs]
    counts = {}
    for r in rs:
        for k, v in (r.counts or {}).items():
            counts[k] = counts.get(k, 0) + v if isinstance(v, (int, float)) else v
    g0 = graphs[0]
    return {"ready": all(r.ready for r in rs), "counts": counts, "graphs": len(graphs),
            "store": type(getattr(g0, "store", None)).__name__, "llm": bool(chat_fn)}


@app.get("/api/drugs")
def drugs(q: str = ""):
    if not q.strip(): return []
    hits = sorted((h for g in graphs for h in g.search(q[:80], types=["Drug"], kinds=["entity"], k=8).hits), key=lambda h: -h.score)
    seen, out = set(), []
    for h in hits:
        if h.id not in seen and engine.use(h.id) and h.id in engine._home:
            seen.add(h.id); out.append({"id": h.id, "name": h.entity.name if h.entity else h.id})
    return out[:8]


@app.post("/api/ask")
def ask(body: Ask):
    r = engine.ask(body.question, as_of=body.as_of, answer=True)
    r.pop("llm", None)
    return r


@app.get("/api/changes")
def changes(drug: str):
    if not drug.startswith("drug:"): raise HTTPException(400, "drug id like drug:orlistat")
    return changes_for(engine, drug)


@app.get("/api/compare")
def compare(drug: str, section: str):
    return compare_section(engine, drug, section)


@app.post("/api/check-meds")
def meds(body: Meds):
    return check_meds(engine, [d[:80] for d in body.drugs])


@app.get("/api/donate")
def donate(drug: str):
    if not 2 < len(drug) < 80: raise HTTPException(400, "medicine name, 3-80 characters")
    return donate_check(engine, drug)


_FEED = {}


def _rows_from_labels():
    """The same rows the graph's CHANGED relations hold, built from the label data they were built from."""
    out = []
    for vs in V.values():
        v = vs[-1]
        for ch in v.recent_changes:
            for num in dict.fromkeys(ch["sections"]):
                if num in v.sections:
                    out.append({"drug": v.drug_name, "section": num, "section_name": labels.SECTION_NAMES.get(num, num),
                                "date": ch["date"], "removed": bool(ch["removed"]), "drug_id": f"drug:{v.drug_id}",
                                "label_version": f"labelversion:{v.drug_id}-{v.effective.isoformat()}", "set_id": v.set_id})
    return sorted(out, key=lambda x: (x["drug"].lower(), x["date"], x["section"]))


def _feed_all():
    # The change list is fixed for a build, and the graph client takes one call at a time: read it once, then filter here.
    if "all" not in _FEED:
        try:  # one indexed lookup per newer label version: a whole-graph scan times out on HydraDB (30 s limit)
            lvs = [f"labelversion:{vs[-1].drug_id}-{vs[-1].effective.isoformat()}" for vs in V.values()
                   if len(vs) > 1 and vs[-1].recent_changes]
            _FEED["all"], _FEED["via"] = change_feed(graphs, version_ids=lvs)["rows"], "graph: CHANGED relations"
        except Exception as e:  # keep the feature up; say plainly where the rows came from and why
            _FEED["all"], _FEED["via"] = _rows_from_labels(), "label data (graph read failed: " + repr(e)[:300] + ")"
    return _FEED["all"]


def _classes_of(drug_id):
    sid = next((vs[-1].set_id for vs in V.values() if f"drug:{vs[-1].drug_id}" == drug_id), None)
    return {c.replace(" [EPC]", "").lower() for c in labels.names(sid)[1].get("pharm_class_epc", [])} if sid else set()


@app.get("/api/feed")
def feed(q: str = "", section: str = "", period: str = "", drug_class: str = ""):
    """Label changes across every label: by a plain question ("which drugs changed their warnings in 2026?") or filters."""
    if q.strip():
        try:
            f = feed_query(graphs, q[:200])
        except Exception:
            f = feed_query([], q[:200])
            allc = {c.replace(" [EPC]", "") for vs in V.values() for c in labels.names(vs[-1].set_id)[1].get("pharm_class_epc", [])}
            f["drug_class"] = max((c for c in allc if c.lower() in q.lower()), key=len, default=None)
    else:
        f = {"section": section or None, "period": period or None, "drug_class": drug_class or None}
    rows = [r for r in _feed_all() if (not f["section"] or r["section"] == f["section"])
            and (not f["period"] or r["date"].startswith(f["period"]))
            and (not f["drug_class"] or f["drug_class"].lower() in _classes_of(r["drug_id"]))]
    return {"filters": f, "drugs": sorted({r["drug"] for r in rows}, key=str.lower), "rows": rows, "via": _FEED.get("via")}


class Watch(BaseModel):
    drugs: list[str] = Field(min_length=1, max_length=20)


@app.post("/api/watch")
def watch(body: Watch):
    """Label Watch: for each medicine someone takes, every change the FDA lists on its current label."""
    rows, out = _feed_all(), []
    for n in body.drugs:
        n = n.strip()[:80]
        d = engine.drug(n, exact=True) if len(n) > 2 else None
        out.append({"asked": n, "drug": d, "changes": [r for r in rows if r["drug_id"] == d] if d else []})
    return {"medicines": out, "source": "Recent Major Changes on each current FDA label (openFDA, 2026)", "via": _FEED.get("via")}


def _warm_feed():
    try:
        _feed_all()
    except Exception:
        pass


import threading
threading.Thread(target=_warm_feed, daemon=True).start()  # read the change feed once at start, not on a visitor's click


if (ROOT / "public").exists():
    app.mount("/", StaticFiles(directory=ROOT / "public", html=True), name="site")
