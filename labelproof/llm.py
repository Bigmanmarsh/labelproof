"""One LLM client for every arm (same model, same settings), via OpenRouter or NanoGPT
(both OpenAI-compatible, same open model openai/gpt-oss-20b; whichever key is in .env is used).

Every call is logged with tokens, dollar cost (from OpenRouter's own `usage.cost`)
and wall-clock latency, so accuracy, cost and latency come from the same record.
The key is read from the environment or a local .env file, never from code.
"""
import json, os, time, urllib.request
from pathlib import Path

PROVIDERS = {  # name: (key variable, chat URL, list price $/1M tokens in, out for gpt-oss-20b)
    "openrouter": ("OPENROUTER_API_KEY", "https://openrouter.ai/api/v1/chat/completions", None),
    "nanogpt": ("NANOGPT_API_KEY", "https://api.nano-gpt.com/api/v1/chat/completions", (0.03, 0.14)),
}
MODEL = os.environ.get("LP_MODEL", "openai/gpt-oss-20b")


def _env(name):
    if os.environ.get(name):
        return os.environ[name]
    for p in (Path.cwd() / ".env", Path(__file__).resolve().parents[2] / ".env"):
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                if line.startswith(name + "="):
                    return line.split("=", 1)[1].strip().strip('"')
    return None


def provider():
    for name, (var, url, price) in PROVIDERS.items():
        k = _env(var)
        if k:
            return name, k, url, price
    raise SystemExit("No LLM key: put OPENROUTER_API_KEY=... or NANOGPT_API_KEY=... in .env")


def chat(messages, *, model=MODEL, max_tokens=512, temperature=0.0, seed=0, retries=4):
    """Returns (text, record). record = model, tokens in/out, cost_usd, latency_s."""
    name, key, url, price = provider()
    extra = {"reasoning": {"effort": "low"}, "usage": {"include": True}} if name == "openrouter" else {"reasoning_effort": "low"}
    body = json.dumps({"model": model, "messages": messages, "max_tokens": max_tokens,
                       "temperature": temperature, "seed": seed, **extra}).encode()
    req = urllib.request.Request(url, body, {"Authorization": f"Bearer {key}",
                                             "Content-Type": "application/json",
                                             "X-Title": "LabelProof eval"})
    for attempt in range(retries):
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                out = json.load(r)
            lat = time.perf_counter() - t0
            u = out.get("usage", {})
            rec = {"model": out.get("model", model), "tok_in": u.get("prompt_tokens", 0),
                   "tok_out": u.get("completion_tokens", 0), "provider": name,
                   "cost_usd": u.get("cost") if u.get("cost") is not None else
                   round((u.get("prompt_tokens", 0) * price[0] + u.get("completion_tokens", 0) * price[1]) / 1e6, 8) if price else 0.0,
                   "latency_s": round(lat, 3)}
            return (out["choices"][0]["message"].get("content") or "").strip(), rec
        except Exception as e:  # rate limit / transient: back off, then give up loudly
            if attempt == retries - 1:
                raise
            time.sleep(2 ** attempt * 3)
