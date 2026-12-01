"""AI assistant, model management, simulator control, health and WebSocket stream."""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse

from intellimaintain.api.deps import current_user, decode_token, require
from intellimaintain.common.config import BACKEND_DIR
from intellimaintain.db.models import User
from intellimaintain.simulator.attacks import SCENARIOS

router = APIRouter(tags=["system"])


# ============================================================================ AI assistant
@router.post("/api/agent/chat")
async def chat(body: dict, request: Request, user: User = Depends(current_user)):
    message = (body.get("message") or "").strip()
    if not message:
        raise HTTPException(400, "message is required")
    if len(message) > 4000:
        raise HTTPException(400, "message too long (max 4000 characters)")
    agent = request.app.state.agent

    async def stream():
        try:
            async for event in agent.chat(message, body.get("session_id"), user.username):
                yield f"data: {json.dumps(event, default=str)}\n\n"
        except Exception as exc:  # pragma: no cover - surfaced to the UI
            yield f"data: {json.dumps({'type': 'error', 'message': str(exc)})}\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/api/agent/status")
def agent_status(request: Request, _: User = Depends(current_user)):
    return request.app.state.agent.status


@router.get("/api/agent/sessions")
def agent_sessions(request: Request, user: User = Depends(current_user)):
    return request.app.state.agent.sessions(user.username)


@router.get("/api/agent/sessions/{session_id}")
def agent_session(session_id: str, request: Request, _: User = Depends(current_user)):
    return request.app.state.agent.history(session_id)


# ============================================================================ ML models
@router.get("/api/models")
def models(request: Request, _: User = Depends(current_user)):
    p = request.app.state.pipeline
    return {"active_version": p.predictor.version, "backend": p.s.prediction_backend,
            "metrics": p.predictor.metrics(), "training": request.app.state.training}


@router.post("/api/models/retrain")
def retrain(body: dict, request: Request, _: User = Depends(require("admin"))):
    state = request.app.state
    if state.training.get("running"):
        raise HTTPException(409, "training already running")
    args = [sys.executable, "-m", "intellimaintain.ml.train"]
    if body.get("quick"):
        args.append("--quick")
    if body.get("deep_learning"):
        args.append("--dl")
    state.training.update(running=True, started=time.time(), log=[], finished=None, ok=None)

    def run():
        proc = subprocess.Popen(args, cwd=BACKEND_DIR, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        for line in proc.stdout:
            state.training["log"] = (state.training["log"] + [line.rstrip()])[-60:]
            state.bus.publish("training_log", {"line": line.rstrip()})
        ok = proc.wait() == 0
        if ok:
            state.pipeline.predictor.load()
        state.training.update(running=False, finished=time.time(), ok=ok)
        state.bus.publish("training_done", {"ok": ok, "version": state.pipeline.predictor.version})

    threading.Thread(target=run, daemon=True, name="retrain").start()
    return {"started": True}


# ============================================================================ simulator (demo / testing)
@router.get("/api/simulator/state")
def simulator_state(request: Request, _: User = Depends(current_user)):
    return {"state": request.app.state.pipeline.sim_state, "attack_scenarios": SCENARIOS,
            "faults": ["bearing_wear", "imbalance_misalignment", "overheating", "electrical_fault"]}


@router.post("/api/simulator/command")
def simulator_command(body: dict, request: Request, user: User = Depends(require("engineer"))):
    action = body.get("action")
    allowed = {"inject_fault", "repair", "power_off", "power_on", "set_load", "set_time_scale"}
    if user.role == "admin":
        allowed.add("attack")
    if action not in allowed:
        raise HTTPException(400 if action not in allowed | {"attack"} else 403, f"action '{action}' not allowed")
    if not request.app.state.pipeline.simulator_control(body):
        raise HTTPException(503, "MQTT broker not connected")
    return {"sent": True}


# ============================================================================ health
@router.get("/api/health")
def health(request: Request):
    st = request.app.state
    return {"status": "ok", "mqtt_connected": st.pipeline.mqtt_connected, "model": st.pipeline.predictor.version,
            "agent": st.agent.status["mode"], "time": time.time()}


@router.get("/api/system/status")
def system_status(request: Request, _: User = Depends(current_user)):
    st = request.app.state
    p = st.pipeline
    return {"plant": st.settings.plant_name, "mqtt_connected": p.mqtt_connected, "queue_depth": p.queue.qsize(),
            "pipeline": dict(p.stats), "ids": dict(p.ids.stats), "broker": p.broker_stats,
            "model_version": p.predictor.version, "agent": st.agent.status,
            "notification_channels": p.notifier.channels, "uptime_s": int(time.time() - st.started)}


# ============================================================================ WebSocket
@router.websocket("/ws")
async def websocket(ws: WebSocket):
    token = ws.query_params.get("token", "")
    if not decode_token(token):
        await ws.close(code=4401)
        return
    await ws.accept()
    bus = ws.app.state.bus
    q = bus.subscribe()
    try:
        await ws.send_text(json.dumps({"type": "hello", "data": {"mqtt_connected": ws.app.state.pipeline.mqtt_connected}}))
        while True:
            try:
                msg = await asyncio.wait_for(q.get(), timeout=25)
                await ws.send_text(msg)
            except asyncio.TimeoutError:
                await ws.send_text('{"type":"ping"}')
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        bus.unsubscribe(q)
