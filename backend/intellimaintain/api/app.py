"""FastAPI application: REST API, WebSocket stream and the built web dashboard.

Usage:  python -m intellimaintain.api.app      (or uvicorn intellimaintain.api.app:app)
"""
from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager
from datetime import timedelta

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import delete

from intellimaintain.api.routes import auth, broker_auth, devices, fleet, operations, system
from intellimaintain.common.config import get_settings
from intellimaintain.common.logging import setup_logging
from intellimaintain.db.database import init_db, session_scope
from intellimaintain.db.models import Prediction, SensorReading, utcnow
from intellimaintain.services.events import bus
from intellimaintain.services.pipeline import IngestionPipeline

log = logging.getLogger("api")


async def _retention_loop(days: int) -> None:
    while True:
        await asyncio.sleep(3600)
        cutoff = utcnow() - timedelta(days=days)

        def purge():
            with session_scope() as db:
                db.execute(delete(SensorReading).where(SensorReading.ts < cutoff))
                db.execute(delete(Prediction).where(Prediction.ts < cutoff))

        try:
            await asyncio.to_thread(purge)
        except Exception as exc:  # pragma: no cover
            log.warning("retention purge failed: %s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    setup_logging("api", s.log_level)
    init_db()
    bus.attach_loop(asyncio.get_running_loop())
    pipeline = IngestionPipeline(s, bus)
    from intellimaintain.agent.service import AgentService

    agent = AgentService(s, pipeline)
    pipeline.alerts.on_critical.append(agent.request_incident_report)
    pipeline.start()
    app.state.settings, app.state.bus, app.state.pipeline, app.state.agent = s, bus, pipeline, agent
    app.state.started, app.state.training, app.state.ingest_auth_cache = time.time(), {"running": False}, {}
    retention = asyncio.create_task(_retention_loop(s.reading_retention_days))
    log.info("IntelliMaintain API ready on http://%s:%d", "localhost" if s.api_host == "0.0.0.0" else s.api_host, s.api_port)
    yield
    retention.cancel()
    pipeline.stop()


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(title="IntelliMaintain API", version="1.0.0", lifespan=lifespan,
                  description="Secure, AI-driven predictive maintenance and conversational diagnostics for Industrial IoT")
    app.add_middleware(CORSMiddleware, allow_origins=s.cors_origin_list, allow_credentials=True,
                       allow_methods=["*"], allow_headers=["*"])
    for r in (auth.router, fleet.router, operations.router, devices.router, system.router, broker_auth.router):
        app.include_router(r)

    dist = s.frontend_dist_dir
    if (dist / "index.html").exists():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            if path.startswith(("api/", "ws", "docs", "openapi.json")):
                return JSONResponse({"detail": "Not Found"}, status_code=404)
            candidate = dist / path
            if path and candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(dist / "index.html")
    else:
        @app.get("/", include_in_schema=False)
        def root():
            return {"message": "IntelliMaintain API running. Build the dashboard with `npm run build` in frontend/ "
                               "or start the dev server with `npm run dev`.", "docs": "/docs"}
    return app


app = create_app()


def main() -> None:
    import uvicorn

    s = get_settings()
    uvicorn.run("intellimaintain.api.app:app", host=s.api_host, port=s.api_port, log_level="warning")


if __name__ == "__main__":
    main()
