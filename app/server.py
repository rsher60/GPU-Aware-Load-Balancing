import asyncio
import os
import re
import time
from typing import Dict, List

import httpx
from fastapi import FastAPI
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel

app = FastAPI()

MOCK_MODE = os.getenv("MOCK_MODE", "true").lower() == "true"

# In GKE, set BACKENDS="l4=http://vllm-l4:8000,t4=http://vllm-t4:8000"
RAW_BACKENDS = os.getenv("BACKENDS", "l4=http://local-l4,t4=http://local-t4")

BACKENDS: List[Dict] = []
for part in RAW_BACKENDS.split(","):
    name, url = part.split("=", 1)
    BACKENDS.append({
        "name": name.strip(),
        "url": url.strip(),
        "tier_weight": 1.0 if "l4" in name.lower() else 2.2,
        "mock_running": 0,
        "mock_waiting": 0,
        "mock_kv": 0.10,
        "served_count": 0,
    })

rr_index = 0


class ChatRequest(BaseModel):
    prompt: str
    max_tokens: int = 60
    mode: str = "gpu_aware"  # "round_robin" or "gpu_aware"


def parse_prometheus_gauge(text: str, metric_name: str, default: float = 0.0) -> float:
    for line in text.splitlines():
        if line.startswith(metric_name + "{") or line.startswith(metric_name + " "):
            match = re.search(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?$", line.strip())
            if match:
                return float(match.group(0))
    return default


async def get_backend_load(b: Dict) -> Dict:
    if MOCK_MODE:
        running = b["mock_running"]
        waiting = b["mock_waiting"]
        kv = min(1.0, b["mock_kv"] + running * 0.14 + waiting * 0.08)
        return {"running": running, "waiting": waiting, "kv": kv}

    try:
        async with httpx.AsyncClient(timeout=1.5) as client:
            resp = await client.get(f"{b['url']}/metrics")
            resp.raise_for_status()
            body = resp.text
            return {
                "running": parse_prometheus_gauge(body, "vllm:num_requests_running", 0.0),
                "waiting": parse_prometheus_gauge(body, "vllm:num_requests_waiting", 0.0),
                "kv": parse_prometheus_gauge(body, "vllm:kv_cache_usage_perc", 0.0),
            }
    except Exception:
        return {"running": 1.0, "waiting": 2.0, "kv": 0.8}


async def pick_backend(mode: str) -> Dict:
    global rr_index
    if mode == "round_robin":
        chosen = BACKENDS[rr_index % len(BACKENDS)]
        rr_index += 1
        return chosen

    best_backend = BACKENDS[0]
    best_score = float("inf")
    for b in BACKENDS:
        load = await get_backend_load(b)
        score = (1.0 + 2.0 * load["running"] + 4.0 * load["waiting"] + 3.0 * load["kv"]) * b["tier_weight"]
        if score < best_score:
            best_score = score
            best_backend = b
    return best_backend


@app.get("/", response_class=HTMLResponse)
def ui():
    with open("app/index.html", "r", encoding="utf-8") as f:
        return f.read()


@app.get("/status")
async def status():
    out = []
    for b in BACKENDS:
        load = await get_backend_load(b)
        out.append({
            "name": b["name"],
            "served_count": b["served_count"],
            "running": load["running"],
            "waiting": load["waiting"],
            "kv_cache": round(load["kv"], 2),
        })
    return {"backends": out, "mock_mode": MOCK_MODE}


@app.post("/chat/stream")
async def chat_stream(req: ChatRequest):
    backend = await pick_backend(req.mode)
    backend["served_count"] += 1
    start_ts = time.perf_counter()

    async def event_gen():
        first_token_seen = False
        ttft_ms = 0.0

        if MOCK_MODE:
            is_heavy = len(req.prompt) > 180 or req.max_tokens > 150
            queue_delay = max(0.0, (backend["mock_running"] - 1) * 0.25)
            backend["mock_waiting"] += 1 if queue_delay > 0 else 0
            await asyncio.sleep(queue_delay)
            backend["mock_waiting"] = max(0, backend["mock_waiting"] - 1)
            backend["mock_running"] += 1

            step_delay = 0.03 if "l4" in backend["name"].lower() else 0.08
            words = (
                f"[{backend['name']} | mode={req.mode}] "
                + ("Deep analysis response: " if is_heavy else "Quick reply: ")
                + " ".join(["token" + str(i) for i in range(1, min(req.max_tokens, 25) + 1)])
            ).split()

            try:
                for w in words:
                    await asyncio.sleep(step_delay)
                    if not first_token_seen:
                        first_token_seen = True
                        ttft_ms = (time.perf_counter() - start_ts) * 1000
                        yield f"data: {{\"meta\": true, \"backend\": \"{backend['name']}\", \"ttft_ms\": {ttft_ms:.1f}}}\n\n"
                    yield f"data: {{\"token\": \"{w} \"}}\n\n"
            finally:
                backend["mock_running"] = max(0, backend["mock_running"] - 1)
        else:
            payload = {
                "model": os.getenv("MODEL_NAME", "Qwen/Qwen2.5-1.5B-Instruct"),
                "messages": [{"role": "user", "content": req.prompt}],
                "max_tokens": req.max_tokens,
                "stream": True,
            }
            async with httpx.AsyncClient(timeout=120.0) as client:
                async with client.stream("POST", f"{backend['url']}/v1/chat/completions", json=payload) as r:
                    async for line in r.aiter_lines():
                        if not line.startswith("data: "):
                            continue
                        chunk = line[6:]
                        if chunk == "[DONE]":
                            break
                        if not first_token_seen:
                            first_token_seen = True
                            ttft_ms = (time.perf_counter() - start_ts) * 1000
                            yield f"data: {{\"meta\": true, \"backend\": \"{backend['name']}\", \"ttft_ms\": {ttft_ms:.1f}}}\n\n"
                        yield f"data: {{\"raw\": {chunk}}}\n\n"

        yield "data: {\"done\": true}\n\n"

    return StreamingResponse(event_gen(), media_type="text/event-stream")
