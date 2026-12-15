"""Aday Profili (profile.json) görüntüleme ve güncelleme uç noktaları."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException, Request, status

from app.db import DEFAULT_KEYWORDS, DEFAULT_OFFICE_CITIES, DEFAULT_SOURCES, get_conn, utc_now_iso
from app.models import CandidateProfile, CandidateProfileUpdate
from app.services.pipeline import is_scan_locked
from app.services.profile_store import delete_profile, load_profile, save_profile

router = APIRouter(prefix="/api/profile", tags=["profile"])


@router.get("")
def get_profile(request: Request) -> dict[str, Any]:
    """Aktif aday profilini (data/profile.json) döner."""
    profile_path = getattr(request.app.state, "profile_path", None)
    profile = load_profile(profile_path)
    if not profile:
        return {"active": False, "profile": None}
    return {"active": True, "profile": profile.model_dump()}


@router.put("")
def update_profile(payload: CandidateProfileUpdate, request: Request) -> dict[str, Any]:
    """Aday profilini günceller ve istenirse arama anahtar kelimelerini senkronlar."""
    profile_path = getattr(request.app.state, "profile_path", None)
    db_path = getattr(request.app.state, "db_path", None)

    profile_data = CandidateProfile(**payload.model_dump(exclude={"sync_keywords"}))
    saved = save_profile(profile_data, profile_path=profile_path)

    if payload.sync_keywords:
        queries = saved.suggested_queries or saved.target_titles
        if queries:
            with get_conn(db_path) as conn:
                cfg = conn.execute("SELECT keywords_json FROM search_configs WHERE id = 1").fetchone()
                current_kws = json.loads(cfg["keywords_json"]) if cfg else []
                if not current_kws or current_kws == DEFAULT_KEYWORDS or payload.sync_keywords:
                    conn.execute(
                        "UPDATE search_configs SET keywords_json = ?, updated_at = ? WHERE id = 1",
                        (json.dumps(queries[:6], ensure_ascii=False), utc_now_iso()),
                    )

    return {"active": True, "profile": saved.model_dump()}


@router.delete("")
def reset_profile(request: Request, clear_jobs: bool = True) -> dict[str, Any]:
    """Aday profilini ve istenirse tüm çekilen ilan/tarama geçmişini sıfırlar."""
    if is_scan_locked():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Devam eden tarama tamamlanmadan profil ve veriler sıfırlanamaz.",
        )

    profile_path = getattr(request.app.state, "profile_path", None)
    db_path = getattr(request.app.state, "db_path", None)
    removed = delete_profile(profile_path)

    if clear_jobs:
        with get_conn(db_path) as conn:
            conn.execute("DELETE FROM jobs")
            conn.execute("DELETE FROM scan_runs")
            conn.execute(
                """
                UPDATE search_configs
                SET keywords_json = ?, sources_json = ?, office_cities_json = ?, hours_old = 720,
                    local_days = 30, tr_days = 30, global_days = 30,
                    max_results_per_query = 25, include_global_remote = 1,
                    include_hybrid = 1, only_target_cities_in_office = 1, updated_at = ?
                WHERE id = 1
                """,
                (
                    json.dumps(DEFAULT_KEYWORDS, ensure_ascii=False),
                    json.dumps(DEFAULT_SOURCES, ensure_ascii=False),
                    json.dumps(DEFAULT_OFFICE_CITIES, ensure_ascii=False),
                    utc_now_iso(),
                ),
            )

    return {
        "active": False,
        "profile": None,
        "profile_deleted": removed,
        "jobs_cleared": clear_jobs,
    }
