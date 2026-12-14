"""LabelProof engine on a free Hugging Face Space (CPU Basic: 2 vCPU, 16 GB).

Boot, in order, while a small server already answers on the Space port (the site falls back to recorded answers
until the engine is ready, and says so):
  1. pull the official HydraDB 0.5.0 image from ghcr.io (public), keep graph-node and its own Linux libraries
     (it needs glibc 2.38; the Space's OS may be older, so it runs with the image's own loader);
  2. start HydraDB on 127.0.0.1 only, with a random token written to a private file;
  3. download this repo from GitHub and the pinned FDARxBench data (hash-checked);
  4. build the label graph inside HydraDB (scripts/build_graph.py + build_interactions.py), same as the Dockerfile;
  5. load the LabelProof app and serve it.
"""
import io, json, os, secrets, subprocess, sys, tarfile, threading, time, traceback, urllib.request, zipfile
from pathlib import Path

ROOT = Path(os.environ.get("LP_SPACE_ROOT", "/tmp/lp"))
HROOT, BASE, APP = ROOT / "hydra", ROOT / "var", ROOT / "app"
REPO_ZIP = os.environ.get("LP_REPO_ZIP", "https://github.com/Bigmanmarsh/labelproof/archive/refs/heads/main.zip")
IMAGE, TAG = "hydra-db/hydradb", "0.5.0"
LIBDIR = "usr/lib/x86_64-linux-gnu"
STATE = {"stage": "starting", "since": time.time(), "error": None}
REAL = None


def say(msg):
    STATE["stage"] = msg
    print(f"[space] {time.strftime('%H:%M:%S')} {msg}", flush=True)


def pull_hydra():
    tok = json.load(urllib.request.urlopen(f"https://ghcr.io/token?scope=repository:{IMAGE}:pull", timeout=60))["token"]
    acc = ",".join(["application/vnd.oci.image.index.v1+json", "application/vnd.docker.distribution.manifest.list.v2+json",
                    "application/vnd.oci.image.manifest.v1+json", "application/vnd.docker.distribution.manifest.v2+json"])
    get = lambda u: urllib.request.urlopen(urllib.request.Request(
        f"https://ghcr.io/v2/{IMAGE}/{u}", headers={"Authorization": "Bearer " + tok, "Accept": acc}), timeout=600)
    man = json.load(get("manifests/" + TAG))
    if "manifests" in man:
        d = [m for m in man["manifests"] if m.get("platform", {}).get("architecture") == "amd64"][0]["digest"]
        man = json.load(get("manifests/" + d))
    HROOT.mkdir(parents=True, exist_ok=True)
    for layer in man["layers"]:
        t = tarfile.open(fileobj=io.BytesIO(get("blobs/" + layer["digest"]).read()))
        keep = [m for m in t.getmembers() if (m.name.startswith(LIBDIR + "/") or m.name == "usr/local/bin/graph-node")
                and not os.path.basename(m.name).startswith(".wh.") and (m.isfile() or m.issym() or m.islnk() or m.isdir())]
        try:
            t.extractall(HROOT, members=keep, filter="fully_trusted")
        except TypeError:
            t.extractall(HROOT, members=keep)
    node = HROOT / "usr/local/bin/graph-node"
    node.chmod(0o755)
    loader = HROOT / LIBDIR / "ld-linux-x86-64.so.2"
    loader.chmod(0o755)
    return [str(loader), "--library-path", str(HROOT / LIBDIR), str(node)]


def start_hydra(cmd):
    for d in ("store", "cache", "secrets"):
        (BASE / d).mkdir(parents=True, exist_ok=True)
    tokf = BASE / "secrets/auth-token"
    tokf.write_text(secrets.token_hex(32))
    tokf.chmod(0o600)
    env = dict(os.environ, CLOUD_PROVIDER="local", LOCAL_PATH=str(BASE / "store"), GRAPH_NAMESPACE="default",
               GRAPH_ID="default", GRAPH_CELL_ID="cell-0", GRAPH_CELLS="cell-0", GRAPH_NODE_ID="node-0",
               GRAPH_BOLT_ADDR="127.0.0.1:7687", GRAPH_HTTP_ADDR="127.0.0.1:8443", GRAPH_ADMIN_ADDR="127.0.0.1:9090",
               GRAPH_BOLT_NODE_ADDRESSES="node-0=127.0.0.1:7687", GRAPH_ADVERTISED_BOLT_ADDR="127.0.0.1:7687",
               GRAPH_DATA_CACHE_DIR=str(BASE / "cache"), GRAPH_AUTH_TOKEN_FILE=str(tokf), GRAPH_ALLOW_PLAINTEXT="true",
               GRAPH_SLATE_DB_CACHE_BYTES="536870912", GRAPH_MAX_GRAPHBLAS_BYTES="268435456",
               GRAPH_DATA_CACHE_BYTES="1073741824", GRAPHBLAS_NTHREADS="2", OMP_NUM_THREADS="2",
               TOKIO_WORKER_THREADS="2", RUST_LOG="error", GRAPH_LOG_LEVEL="error", GRAPH_USAGE_REPORT_ENABLED="false",
               RUST_MIN_STACK="33554432", HOME=str(BASE))
    proc = subprocess.Popen(cmd, cwd=BASE, env=env)
    for i in range(300):
        if proc.poll() is not None:
            raise RuntimeError(f"HydraDB exited with code {proc.returncode}")
        try:
            urllib.request.urlopen("http://127.0.0.1:9090/readyz", timeout=3)
            say(f"HydraDB 0.5.0 ready after {i}s")
            break
        except Exception:
            time.sleep(1)
    else:
        raise RuntimeError("HydraDB not ready after 300s")
    os.environ.update(HYDRA_URI="bolt://127.0.0.1:7687", HYDRA_TOKEN_FILE=str(tokf))
    return proc


def fetch_repo():
    z = zipfile.ZipFile(io.BytesIO(urllib.request.urlopen(REPO_ZIP, timeout=300).read()))
    top = z.namelist()[0].split("/")[0]
    for n in z.namelist():
        if n.endswith("/") or not n.startswith(top + "/"):
            continue
        out = APP / n[len(top) + 1:]
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(z.read(n))


def run(script):
    t0 = time.time()
    r = subprocess.run([sys.executable, script], cwd=APP, env=dict(os.environ, PYTHONUNBUFFERED="1", LP_ROOT=str(APP)))
    if r.returncode:
        raise RuntimeError(f"{script} failed with code {r.returncode}")
    say(f"{script} done in {time.time() - t0:.0f}s")


def boot():
    global REAL
    try:
        say("pulling HydraDB 0.5.0 from ghcr.io")
        cmd = pull_hydra()
        say("starting HydraDB")
        start_hydra(cmd)
        say("downloading LabelProof from GitHub")
        fetch_repo()
        os.environ["LP_ROOT"] = str(APP)
        run("scripts/fetch_data.py")
        say("building the label graph inside HydraDB (about 20 minutes)")
        run("scripts/build_graph.py")
        run("scripts/build_interactions.py")
        say("starting the app (its own process, like the Docker image)")
        app_proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", str(APP_PORT),
                                     "--workers", "1", "--log-level", "info"], cwd=APP,
                                    env=dict(os.environ, PYTHONUNBUFFERED="1", LP_ROOT=str(APP)))
        for _ in range(600):
            if app_proc.poll() is not None:
                raise RuntimeError(f"app exited with code {app_proc.returncode}")
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{APP_PORT}/config.js", timeout=3)
                break
            except Exception:
                time.sleep(1)
        REAL = True
        say("app is up; self-test follows")
        selftest()
    except Exception as e:
        STATE["error"] = f"{type(e).__name__}: {e}"
        traceback.print_exc()
        say("boot failed: " + STATE["error"])


APP_PORT = 8001


def selftest():
    """Time one call of each kind against the live engine and log it (shows up in the Space logs)."""
    tests = [("GET", "/api/donate?drug=Plavix", None), ("GET", "/api/drugs?q=orlistat", None),
             ("GET", "/api/changes?drug=drug%3Aorlistat", None),
             ("POST", "/api/ask", {"question": "Is orlistat contraindicated in pregnancy?"}),
             ("POST", "/api/check-meds", {"drugs": ["Paxlovid", "digoxin", "cyclosporine"]}),
             ("GET", "/api/health", None)]
    for method, path, body in tests:
        t0 = time.time()
        try:
            req = urllib.request.Request(f"http://127.0.0.1:{APP_PORT}{path}", json.dumps(body).encode() if body else None,
                                         {"Content-Type": "application/json"}, method=method)
            out = urllib.request.urlopen(req, timeout=600).read().decode()[:160]
        except Exception as e:
            out = f"FAILED {type(e).__name__}: {e}"
        print(f"[selftest] {path} {time.time() - t0:.1f}s {out}", flush=True)
    say("live")


async def proxy(scope, receive, send):
    import httpx
    body = b""
    while True:
        m = await receive()
        body += m.get("body", b"")
        if not m.get("more_body"):
            break
    path = scope.get("path", "/").removeprefix(scope.get("root_path", "")) or "/"
    url = f"http://127.0.0.1:{APP_PORT}{path}" + (("?" + scope["query_string"].decode()) if scope.get("query_string") else "")
    headers = [(k, v) for k, v in scope.get("headers", []) if k.lower() not in (b"host", b"content-length")]
    try:
        async with httpx.AsyncClient(timeout=300) as c:
            r = await c.request(scope["method"], url, content=body, headers=headers)
        out_headers = [(k.encode(), v.encode()) for k, v in r.headers.items()
                       if k.lower() not in ("content-length", "transfer-encoding", "connection", "content-encoding")]
        await send({"type": "http.response.start", "status": r.status_code, "headers": out_headers})
        await send({"type": "http.response.body", "body": r.content})
    except Exception as e:
        await send({"type": "http.response.start", "status": 502,
                    "headers": [(b"content-type", b"application/json"), (b"access-control-allow-origin", b"*")]})
        await send({"type": "http.response.body", "body": json.dumps({"error": f"engine unreachable: {e}"}).encode()})


async def asgi(scope, receive, send):
    if scope["type"] != "http":
        return
    if REAL is not None:
        return await proxy(scope, receive, send)
    path = scope.get("path", "/").removeprefix(scope.get("root_path", ""))
    status, body = (503, {"error": "The live engine is starting: " + STATE["stage"], "stage": STATE["stage"],
                          "error_detail": STATE["error"], "seconds": int(time.time() - STATE["since"])})
    if path in ("/", "/index.html"):
        status = 200
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"access-control-allow-origin", b"*")]})
    await send({"type": "http.response.body", "body": json.dumps(body).encode()})


def status_md():
    if REAL is not None:
        return ("### Engine: **live**\nHydraDB 0.5.0 + SelfGraph, label graph loaded.\n\n"
                "API base: `https://bigmanmarsh-labelproof.hf.space/lp` · try "
                "[/lp/api/health](/lp/api/health)\n\nUse it at **https://labelproof-taupe.vercel.app**")
    err = f"\n\nError: `{STATE['error']}`" if STATE["error"] else ""
    return (f"### Engine: starting ({int(time.time() - STATE['since'])} s)\nStage: {STATE['stage']}{err}\n\n"
            "Meanwhile the website answers its examples from responses recorded from this same engine: "
            "**https://labelproof-taupe.vercel.app**")


if __name__ == "__main__":
    # Free Spaces run on ZeroGPU, which requires a Gradio app with at least one @spaces.GPU function.
    # LabelProof needs no GPU: this one is never called. The engine is mounted under /lp next to the Gradio page.
    import gradio as gr
    try:
        import spaces

        @spaces.GPU
        def gpu_not_needed():
            return "LabelProof runs on CPU; no GPU is used."
    except Exception:
        def gpu_not_needed():
            return "LabelProof runs on CPU; no GPU is used."

    threading.Thread(target=boot, daemon=True).start()
    with gr.Blocks(title="LabelProof engine") as demo:
        gr.Markdown("# LabelProof engine\nAsk any FDA drug label, get the exact line. Source: "
                    "[github.com/Bigmanmarsh/labelproof](https://github.com/Bigmanmarsh/labelproof)")
        md = gr.Markdown(status_md())
        btn = gr.Button("Refresh status")
        btn.click(status_md, None, md)
        gr.Button("GPU check (not used)", visible=False).click(gpu_not_needed, None, None)
    from starlette.routing import Mount
    demo.launch(server_name="0.0.0.0", server_port=int(os.environ.get("PORT", 7860)), prevent_thread_lock=True,
                ssr_mode=False)  # SSR puts a Node server in front that would swallow /lp
    demo.app.router.routes.insert(0, Mount("/lp", app=asgi))
    print("[space] engine mounted at /lp", flush=True)
    demo.block_thread()
