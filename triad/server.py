"""FastAPI + WebSocket server.   uvicorn triad.server:app --reload

WS protocol (client → server):
  {"type":"start","mode":"pipeline|panel","problem":str,"mock":bool,
   pipeline: "threshold":num,"max_attempts":int,"max_cycles":int
   panel:    "max_rounds":int,"approve_rounds":bool,"approve_final":bool}
  {"type":"gate","action":"continue|stop|approve|revise|reject","note":str}
Server → client: {"type":"event","event":{...}} | {"type":"gate","name":...} | {"type":"done"} | {"type":"error","message":str}
"""
from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .agents import build_agents, build_pipeline_agents
from .agents.mock_pipeline import mock_page_fetcher
from .attachments import MAX_BYTES, MAX_FILES, AttachmentError, Store, docs_block, make_image_reader, public, safe_name
from .config import load_settings
from .gates import Policy
from .memory import Memory
from .orchestrator import Orchestrator, TriadError
from .pipeline import Pipeline, PipelineError

settings = load_settings()
memory = Memory(settings.db_path)
app = FastAPI(title="TRIAD AI")
WEB = Path(__file__).resolve().parent.parent / "web"


app.mount("/static", StaticFiles(directory=WEB), name="static")
uploads = Store(settings.uploads_dir)


@app.get("/")
async def index():
    return FileResponse(WEB / "index.html")


@app.post("/api/attachments")
async def upload(files: list[UploadFile] = File(...)):
    """Extract text from each file now so the browser can show what was understood. Failures are per file."""
    out = []
    for f in files[:MAX_FILES]:
        data = await f.read(MAX_BYTES + 1)
        try:
            out.append(public(uploads.save(f.filename or "file", data)))
        except AttachmentError as e:
            out.append({"name": safe_name(f.filename or "file"), "error": str(e)})
    return out


@app.delete("/api/attachments/{aid}")
async def drop_attachment(aid: str):
    return {"deleted": uploads.delete(aid)}


@app.get("/api/agents")
async def agents_status(mode: str = "pipeline"):
    try:
        if mode == "pipeline":
            return [{**a.describe(), "role": r} for r, a in build_pipeline_agents(settings).items()]
        return [a.describe() for a in build_agents(settings).values()]
    except Exception as e:  # noqa: BLE001 - e.g. a CLI that is not installed
        raise HTTPException(503, str(e))


@app.get("/api/sessions")
async def sessions():
    return memory.list_sessions()


@app.get("/api/sessions/{sid}")
async def session(sid: str):
    s = memory.get_session(sid)
    if not s:
        raise HTTPException(404, "no such session")
    return {**s, "messages": memory.messages(sid)}


@app.websocket("/ws")
async def ws(socket: WebSocket):
    await socket.accept()
    gate_future: asyncio.Future | None = None
    task: asyncio.Task | None = None

    async def send(obj: dict):
        try:
            await socket.send_json(obj)
        except Exception:  # client went away
            pass

    async def emit(ev: dict):
        await send({"type": "event", "event": ev})

    async def gate(name: str, payload: dict) -> dict:
        nonlocal gate_future
        gate_future = asyncio.get_running_loop().create_future()
        await send({"type": "gate", "name": name, "payload": payload})
        try:
            return await gate_future
        finally:
            gate_future = None

    async def run_pipeline(msg: dict):
        try:
            agents = build_pipeline_agents(settings, force_mock=bool(msg.get("mock")), modes=msg.get("modes"))
            thr = min(100.0, max(0.0, float(msg.get("threshold", 80))))
            policy = Policy(threshold=thr, solution_threshold=thr,
                            max_attempts=min(5, max(1, int(msg.get("max_attempts", 3)))),
                            max_cycles=min(5, max(1, int(msg.get("max_cycles", 3)))),
                            research_shards=settings.research_shards, evidence_weight=settings.evidence_weight)
        except Exception as e:  # noqa: BLE001
            await send({"type": "error", "message": str(e)})
            return
        all_mock = all(getattr(a, "is_mock", False) for a in agents.values())

        async def no_check(urls):
            return {u: "ok" for u in urls}

        pipe = Pipeline(agents, memory, emit=emit, policy=policy, url_checker=no_check if all_mock else None,
                        timeout=max(settings.timeout_s * 3, 900),
                        image_reader=make_image_reader(settings.innovator_model, mock=all_mock),
                        page_fetcher=mock_page_fetcher if all_mock else None)
        try:
            await pipe.run(str(msg.get("problem", "")), uploads.load(list(msg.get("attachments") or [])))
            await send({"type": "done"})
        except (PipelineError, ValueError) as e:
            await send({"type": "error", "message": str(e)})
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            await send({"type": "error", "message": f"{type(e).__name__}: {e}"})

    async def run(msg: dict):
        if msg.get("mode", "pipeline") == "pipeline":
            return await run_pipeline(msg)
        try:
            agents = build_agents(settings, force_mock=bool(msg.get("mock")), modes=msg.get("modes"))
        except Exception as e:  # noqa: BLE001
            await send({"type": "error", "message": str(e)})
            return
        orch = Orchestrator(
            agents, memory, emit=emit,
            gate=gate if (msg.get("approve_rounds") or msg.get("approve_final")) else None,
            max_rounds=int(msg.get("max_rounds", 2)),
            gate_rounds=bool(msg.get("approve_rounds")),
            gate_final=bool(msg.get("approve_final")),
            timeout=settings.timeout_s * 2,
        )
        try:
            docs = [a for a in uploads.load(list(msg.get("attachments") or [])) if a["kind"] != "image"]
            await orch.run(str(msg.get("problem", "")) + docs_block(docs, 12_000))
            await send({"type": "done"})
        except (TriadError, ValueError) as e:
            await send({"type": "error", "message": str(e)})
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            await send({"type": "error", "message": f"{type(e).__name__}: {e}"})

    try:
        while True:
            msg = await socket.receive_json()
            t = msg.get("type")
            if t == "start" and (task is None or task.done()):
                task = asyncio.create_task(run(msg))
            elif t == "gate" and gate_future and not gate_future.done():
                gate_future.set_result({"action": msg.get("action", "continue"), "note": msg.get("note", "")})
    except WebSocketDisconnect:
        pass
    finally:
        if task and not task.done():
            task.cancel()
