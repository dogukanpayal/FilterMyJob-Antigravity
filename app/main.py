"""FilterMyJob — FastAPI uygulama giriş noktası."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.db import get_conn, init_db, utc_now_iso
from app.routers import jobs, profile, scans

STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_app(
    db_path: Path | None = None,
    profile_path: Path | None = None,
) -> FastAPI:
    """FastAPI uygulamasını yapılandırır ve döner."""
    effective_db = db_path or settings.db_path
    effective_profile = profile_path or settings.profile_path

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        application.state.db_path = effective_db
        application.state.profile_path = effective_profile
        application.state.background_tasks = set()
        init_db(effective_db)
        with get_conn(effective_db) as conn:
            conn.execute(
                """
                UPDATE scan_runs
                SET status = 'failed',
                    finished_at = ?,
                    error_message = CASE
                        WHEN error_message = '' THEN 'Sunucu tarama bitmeden kapatıldığı için sonlandırıldı.'
                        ELSE error_message
                    END
                WHERE status = 'running'
                """,
                (utc_now_iso(),),
            )
        yield
        pending: set[asyncio.Task[object]] = getattr(application.state, "background_tasks", set())
        for task in list(pending):
            task.cancel()

    application = FastAPI(
        title="FilterMyJob",
        description="Antigravity destekli kişisel iş ilanı toplayıcı ve yerel karar paneli.",
        version="2.0.0",
        lifespan=lifespan,
    )
    application.state.db_path = effective_db
    application.state.profile_path = effective_profile
    application.state.background_tasks = set()

    application.include_router(profile.router)
    application.include_router(jobs.router)
    application.include_router(scans.router)

    if STATIC_DIR.exists():
        application.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @application.get("/", include_in_schema=False)
    def serve_index() -> FileResponse:
        return FileResponse(str(STATIC_DIR / "index.html"))

    return application


app = create_app()
