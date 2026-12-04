"""Local HTTP adapter for the pinned official Laya SDK; one GPU forward at a time."""
import base64
import gc
import io
import json
import logging
import threading
import time
from pathlib import Path
from typing import Any

import laya
import torch
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from huggingface_hub import snapshot_download
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field

ENGINE_REVISION = "6aee375845724d2cca21d5fd5c043a028dbc1b48"
READER_REVISION = "2fc06364715b967f1860aea9cf38778875588b17"
MAX_BODY = 16 * 1024 * 1024
MAX_LEN = 73728

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("laya-local")
assert torch.cuda.is_available(), "CUDA is required; CPU fallback is disabled"
torch.set_num_threads(1)
log.info("Downloading pinned Vega decision head and Qwen reader")
engine_path = snapshot_download("nandakishorm/vega-U", revision=ENGINE_REVISION,
    allow_patterns=["config.json", "vega_config.json", "engine.safetensors", "port.safetensors", "stats.npz"])
reader_path = snapshot_download("Qwen/Qwen3.5-0.8B", revision=READER_REVISION,
    allow_patterns=["*.json", "*.safetensors", "*.txt", "*.jinja"])
# reader_dir selects the root port by reader name; preserve its published name in a local symlink.
reader_link = Path("/cache/readers/Qwen3.5-0.8B")
reader_link.parent.mkdir(parents=True, exist_ok=True)
if not reader_link.exists():
    reader_link.symlink_to(reader_path, target_is_directory=True)
agent = laya.Agent(vegaml=engine_path, backbone=str(reader_link), device="cuda")
core = agent.vega.engine
assert agent.context_tokens == MAX_LEN, (agent.context_tokens, MAX_LEN)
assert next(core.perc.model.parameters()).device.type == "cuda"
lock = threading.Lock()
app = FastAPI(title="Laya GPU", version="0.5.3", description="Laya 0.5.3 / Vega-U 0.8B. Text or one base64 image. 73,728 prompt tokens; over-limit text is rejected.")


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str = "laya"
    state: Any = None
    image: str | None = None
    questions: dict[str, dict[str, Any]] = Field(min_length=1, max_length=16)


class TokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str
    questions: dict[str, dict[str, Any]] | None = None


@app.middleware("http")
async def body_limit(request: Request, call_next):
    if request.method == "POST":
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > MAX_BODY:
                return JSONResponse(status_code=413, content={"detail": "Request body exceeds 16 MiB"})
        request._body = bytes(body)
    return await call_next(request)


def prompt_info(state, questions):
    from laya.vega import _to_vega_questions
    from vegaml._common import build_prompt, serialize_state
    text = serialize_state(state)
    state_ids = core.perc.tok(text, add_special_tokens=False)["input_ids"]
    rows = {}
    for qid, q in _to_vega_questions(questions).items():
        internal = core._internal(q)
        ids, spans = build_prompt(core.perc.tok, text, internal, MAX_LEN,
            opt_max_tokens=core.cfg["opt_max_tokens"],
            query_first_max_state=core.cfg.get("query_first_max_state", 0), state_ids=state_ids)
        read = spans["state"][1] - spans["state"][0]
        rows[qid] = {"prompt_tokens": len(ids), "state_tokens_read": read,
                     "state_tokens_dropped": max(0, len(state_ids) - read)}
    return {"state_tokens": len(state_ids), "context_length": MAX_LEN, "questions": rows}


@app.get("/health")
def health():
    return {"status": "ok", "model": "laya", "backend": "laya.VegaAgent", "device": str(next(core.perc.model.parameters()).device),
            "gpu": torch.cuda.get_device_name(0), "context_length": MAX_LEN, "gpu_busy": lock.locked(),
            "allocated_mib": round(torch.cuda.memory_allocated() / 2**20, 2),
            "reserved_mib": round(torch.cuda.memory_reserved() / 2**20, 2)}


@app.get("/v1/models")
def models():
    return {"object": "list", "data": [{"id": "laya", "object": "model", "backend": "nandakishorm/vega-U",
        "reader": "Qwen/Qwen3.5-0.8B", "context_length": MAX_LEN, "modalities": ["text", "image"],
        "engine_revision": ENGINE_REVISION, "reader_revision": READER_REVISION,
        "max_parallel_gpu_requests": 1, "max_questions_per_request": 16}]}


@app.post("/tokenize")
def tokenize(body: TokenRequest):
    with lock:
        if body.questions:
            return prompt_info(body.text, body.questions)
        return {"count": len(core.perc.tok(body.text, add_special_tokens=False)["input_ids"]), "context_length": MAX_LEN}


@app.post("/v1/systemone")
def decide(body: DecisionRequest):
    if body.model != "laya":
        raise HTTPException(404, "Use model=laya")
    if (body.state is None) == (body.image is None):
        raise HTTPException(422, "Provide exactly one of state or image")
    with lock:
        info = None
        if body.state is not None:
            try:
                info = prompt_info(body.state, body.questions)
            except (ValueError, TypeError, KeyError) as exc:
                raise HTTPException(422, str(exc)) from exc
            if any(row["state_tokens_dropped"] for row in info["questions"].values()):
                raise HTTPException(422, {"error": "context_length_exceeded", "tokenization": info})
        image = None
        if body.image is not None:
            try:
                encoded = body.image.split(",", 1)[1] if body.image.startswith("data:image/") else body.image
                image = Image.open(io.BytesIO(base64.b64decode(encoded, validate=True)))
                if image.width * image.height > 16_000_000:
                    raise ValueError("Image exceeds 16 megapixels")
                image = image.convert("RGB")
            except Exception as exc:
                raise HTTPException(422, "image must be a base64 encoded image or data URL") from exc
            if agent.vega._vision is None:
                gc.collect()
                torch.cuda.empty_cache()
        large_text = info is not None and max(row["prompt_tokens"] for row in info["questions"].values()) >= 32768
        if large_text:
            # Pinned Vega 0.19 keeps a separate vision reader. Release its lazy copy
            # before long text so both readers do not compete for this 8 GiB GPU.
            agent.vega._vision = None
            core.perc._cap.clear()
            gc.collect()
            torch.cuda.empty_cache()
        torch.cuda.synchronize()
        torch.cuda.reset_peak_memory_stats()
        started = time.monotonic()
        try:
            result = agent.predict(state=body.state, questions=body.questions) if image is None else agent.predict(image=image, questions=body.questions)
            torch.cuda.synchronize()
        except torch.OutOfMemoryError as exc:
            log.exception("GPU out of memory")
            core.perc._cap.clear()
            gc.collect()
            torch.cuda.empty_cache()
            raise HTTPException(503, "GPU out of memory; reduce input length or question count") from exc
        except Exception as exc:
            log.exception("Laya inference failed")
            raise HTTPException(500, str(exc)) from exc
        result["served_model"] = "laya"
        result["measurement"] = {"seconds": round(time.monotonic() - started, 3), "device": "cuda:0",
            "peak_allocated_mib": round(torch.cuda.max_memory_allocated() / 2**20, 2),
            "peak_reserved_mib": round(torch.cuda.max_memory_reserved() / 2**20, 2),
            "tokenization": info}
        log.info("request %s", json.dumps(result["measurement"]))
        if large_text:
            core.perc._cap.clear()
            gc.collect()
            torch.cuda.empty_cache()
        return result


if __name__ == "__main__":
    log.info("Ready: %s", health())
    uvicorn.run(app, host="0.0.0.0", port=8000)
