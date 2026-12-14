"""LabelProof web app: FastAPI over the SelfGraph/HydraDB label graph."""
import json, os, threading, time
from collections import defaultdict, deque
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from labelproof import graph as G, labels
from labelproof.hybrid import Hybrid
from labelproof.engine import Engine, changes_for, compare_section, check_meds, donate_check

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
DAILY_CAP, DAY = int(os.environ.get("DAILY_CAP", "3000")), ["", 0]


@app.middleware("http")
async def rate_limit(request: Request, call_next):
    if request.url.path.startswith("/api/") and request.method == "POST":
        ip = request.headers.get("x-forwarded-for", request.client.host if request.client else "?").split(",")[0]
        q, now = HITS[ip], time.time()
        while q and now - q[0] > WINDOW: q.popleft()
        if len(q) >= LIMIT:
            return JSONResponse({"error": "Too many requests, try again in a minute."}, status_code=429)
        day = time.strftime("%Y-%m-%d")
        if DAY[0] != day: DAY[:] = [day, 0]
        if DAY[1] >= DAILY_CAP:  # whole-site cap on LLM-backed calls per day, so a public demo cannot run up a bill
            return JSONResponse({"error": "Today's free answer budget is used up; the examples still work."}, status_code=429)
        DAY[1] += 1
        q.append(now)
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


HEALTH = {"value": None}


def _health_loop():  # counting the whole graph is slow on a big store: do it in the background, serve the last result
    while True:
        try:
            HEALTH["value"] = _health_now()
        except Exception as e:
            HEALTH["value"] = {"ready": False, "error": f"{type(e).__name__}: {e}", "llm": bool(chat_fn)}
        time.sleep(6 * 3600)  # the graph client runs one call at a time: a full count blocks answers, so rarely


@app.get("/api/health")
def health():
    if HEALTH["value"] is None:
        return {"ready": None, "checking": True, "graphs": len(graphs), "llm": bool(chat_fn),
                "store": type(getattr(graphs[0], "store", None)).__name__}
    return HEALTH["value"]


def _health_now():
    rs = [g.readiness() for g in graphs]
    counts = {}
    for r in rs:
        for k, v in (r.counts or {}).items():
            counts[k] = counts.get(k, 0) + v if isinstance(v, (int, float)) else v
    g0 = graphs[0]
    return {"ready": all(r.ready for r in rs), "counts": counts, "graphs": len(graphs),
            "store": type(getattr(g0, "store", None)).__name__, "llm": bool(chat_fn)}


threading.Thread(target=_health_loop, daemon=True).start()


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


if (ROOT / "public").exists():
    app.mount("/", StaticFiles(directory=ROOT / "public", html=True), name="site")
