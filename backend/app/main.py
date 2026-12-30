from __future__ import annotations

import asyncio
import logging
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path

if sys.platform == "win32":
    _orig_create_subprocess_exec = asyncio.create_subprocess_exec

    async def _no_window_create_subprocess_exec(*args, **kwargs):
        kwargs.setdefault("creationflags", subprocess.CREATE_NO_WINDOW)
        return await _orig_create_subprocess_exec(*args, **kwargs)

    asyncio.create_subprocess_exec = _no_window_create_subprocess_exec

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api import clips, dashboard, settings, streamers, vods
from app.config import PROJECT_ROOT, get_settings
from app.db.database import AsyncSessionLocal, engine, init_db
from app.services.job_manager import JobManager

cfg = get_settings()

logging.basicConfig(
    level=getattr(logging, cfg.log_level.upper(), logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    job_manager = JobManager(AsyncSessionLocal)
    app.state.job_manager = job_manager
    app.state.storage = job_manager.storage
    await job_manager.start()
    try:
        yield
    finally:
        await job_manager.stop()
        await engine.dispose()


app = FastAPI(
    title="ClipForge — Twitch AI Clipper API",
    version="0.1.0",
    description="API автоматического поиска и нарезки лучших моментов Twitch (Live + VOD)",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=cfg.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition", "Content-Range", "Accept-Ranges"],
)

app.include_router(dashboard.router)
app.include_router(streamers.router)
app.include_router(vods.router)
app.include_router(clips.router)
app.include_router(settings.router)


@app.get("/api/health")
async def health_check() -> dict[str, str]:
    return {"status": "ok"}


# Раздача собранного Frontend (frontend/dist) на том же порту для запуска в 1 клик
if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    FRONTEND_DIST = Path(getattr(sys, "_MEIPASS")) / "frontend" / "dist"
else:
    FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"
if (FRONTEND_DIST / "index.html").exists():
    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend-assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa(full_path: str) -> FileResponse:
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")
        candidate = (FRONTEND_DIST / full_path).resolve()
        if full_path and candidate.is_file() and FRONTEND_DIST.resolve() in candidate.parents:
            return FileResponse(candidate)
        return FileResponse(FRONTEND_DIST / "index.html")
