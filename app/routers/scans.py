"""Tarama başlatma, durum izleme, ayarlar ve sağlık kontrolü uç noktaları."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, Request, status

from app.db import DEFAULT_OFFICE_CITIES, get_conn, utc_now_iso
from app.models import SearchSettingsUpdate
from app.services.evaluations import reclassify_jobs_for_settings
from app.services.pipeline import execute_scan_run, is_scan_locked
from app.services.profile_store import load_profile

router = APIRouter(prefix="/api", tags=["scans"])


def _serialize_scan_row(row: Any) -> dict[str, Any]:
    if not row:
        return {"has_scan": False, "scan": None}
    return {
        "has_scan": True,
        "scan": {
            "id": int(row["id"]),
            "started_at": str(row["started_at"]),
            "finished_at": str(row["finished_at"]),
            "status": str(row["status"]),
            "sources_summary": json.loads(row["sources_summary_json"] or "{}"),
            "fetched_count": int(row["fetched_count"]),
            "rule_passed_count": int(row["rule_passed_count"]),
            "scored_count": int(row["scored_count"]),
            "error_message": str(row["error_message"]),
        },
    }


@router.get("/health")
def get_health(request: Request) -> dict[str, Any]:
    """Uygulama sağlık ve özet durumu."""
    db_path = getattr(request.app.state, "db_path", None)
    profile_path = getattr(request.app.state, "profile_path", None)
    profile = load_profile(profile_path)
    with get_conn(db_path) as conn:
        job_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM jobs").fetchone()["cnt"]
    return {
        "status": "ok",
        "active_profile": profile is not None,
        "profile_name": profile.full_name if profile else "",
        "scan_running": is_scan_locked(),
        "total_jobs": int(job_cnt),
    }


@router.get("/settings")
def get_settings(request: Request) -> dict[str, Any]:
    """Arama, hedef şehir ve kapsam tercihlerini döner."""
    db_path = getattr(request.app.state, "db_path", None)
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT * FROM search_configs WHERE id = 1").fetchone()
    row_keys = set(row.keys())
    return {
        "keywords": json.loads(row["keywords_json"]),
        "sources": json.loads(row["sources_json"]),
        "office_cities": (
            json.loads(row["office_cities_json"])
            if "office_cities_json" in row_keys
            else list(DEFAULT_OFFICE_CITIES)
        ),
        "hours_old": int(row["hours_old"]),
        "local_days": int(row["local_days"]) if "local_days" in row_keys else 30,
        "tr_days": int(row["tr_days"]) if "tr_days" in row_keys else 30,
        "global_days": int(row["global_days"]) if "global_days" in row_keys else 30,
        "max_results_per_query": int(row["max_results_per_query"]),
        "include_global_remote": bool(row["include_global_remote"]),
        "include_hybrid": bool(row["include_hybrid"]),
        "only_target_cities_in_office": (
            bool(row["only_target_cities_in_office"])
            if "only_target_cities_in_office" in row_keys
            else True
        ),
    }


@router.put("/settings")
def update_settings(payload: SearchSettingsUpdate, request: Request) -> dict[str, Any]:
    """Arama ayarlarını günceller ve mevcut işlerin kural uygunluğunu yeni şehirlere göre yeniler."""
    db_path = getattr(request.app.state, "db_path", None)
    now_iso = utc_now_iso()
    effective_hours = max(payload.local_days, payload.tr_days, payload.global_days) * 24
    with get_conn(db_path) as conn:
        conn.execute(
            """
            UPDATE search_configs
            SET keywords_json = ?, sources_json = ?, office_cities_json = ?, hours_old = ?,
                local_days = ?, tr_days = ?, global_days = ?,
                max_results_per_query = ?, include_global_remote = ?,
                include_hybrid = ?, only_target_cities_in_office = ?, updated_at = ?
            WHERE id = 1
            """,
            (
                json.dumps(payload.keywords, ensure_ascii=False),
                json.dumps(payload.sources, ensure_ascii=False),
                json.dumps(payload.office_cities, ensure_ascii=False),
                effective_hours,
                payload.local_days,
                payload.tr_days,
                payload.global_days,
                payload.max_results_per_query,
                1 if payload.include_global_remote else 0,
                1 if payload.include_hybrid else 0,
                1 if payload.only_target_cities_in_office else 0,
                now_iso,
            ),
        )

        reclassify_jobs_for_settings(
            conn=conn,
            office_cities=payload.office_cities,
            only_target_cities_in_office=payload.only_target_cities_in_office,
            include_hybrid=payload.include_hybrid,
            include_global_remote=payload.include_global_remote,
            now_iso=now_iso,
        )
    return get_settings(request)


@router.post("/scans/run", status_code=status.HTTP_202_ACCEPTED)
async def trigger_scan(request: Request) -> dict[str, Any]:
    """Arka planda yeni ilan taraması başlatır; aynı anda ikinci taramayı açmaz."""
    db_path = getattr(request.app.state, "db_path", None)
    profile_path = getattr(request.app.state, "profile_path", None)

    if is_scan_locked():
        with get_conn(db_path) as conn:
            running = conn.execute(
                "SELECT * FROM scan_runs WHERE status = 'running' ORDER BY id DESC LIMIT 1"
            ).fetchone()
        data = _serialize_scan_row(running)
        data["already_running"] = True
        return data

    with get_conn(db_path) as conn:
        running = conn.execute(
            "SELECT * FROM scan_runs WHERE status = 'running' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if running:
            data = _serialize_scan_row(running)
            data["already_running"] = True
            return data

        cur = conn.execute(
            "INSERT INTO scan_runs (started_at, status) VALUES (?, 'running')",
            (utc_now_iso(),),
        )
        scan_id = int(cur.lastrowid)
        row = conn.execute("SELECT * FROM scan_runs WHERE id = ?", (scan_id,)).fetchone()

    task_pool: set[asyncio.Task[Any]] = request.app.state.background_tasks
    task = asyncio.create_task(
        execute_scan_run(scan_id=scan_id, db_path=db_path, profile_path=profile_path)
    )
    task_pool.add(task)
    task.add_done_callback(task_pool.discard)

    data = _serialize_scan_row(row)
    data["already_running"] = False
    return data


@router.get("/scans/latest")
def get_latest_scan(request: Request) -> dict[str, Any]:
    """En son taramanın durumunu ve kaynak özetini döner."""
    db_path = getattr(request.app.state, "db_path", None)
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT * FROM scan_runs ORDER BY id DESC LIMIT 1").fetchone()
    return _serialize_scan_row(row)
