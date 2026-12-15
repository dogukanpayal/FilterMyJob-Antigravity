"""İlan listeleme, filtreleme, manuel ekleme, ön eşleştirme ve Antigravity değerlendirme aktarım uç noktaları."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request

from app.db import get_conn, utc_now_iso
from app.models import (
    AntigravityEvaluationBatch,
    JobStatusPatch,
    ManualJobImportRequest,
    RawJobListing,
)
from app.services.evaluations import apply_antigravity_evaluations
from app.services.pipeline import compute_dedup_key
from app.services.profile_store import load_profile, profile_fingerprint
from app.services.scorer import score_job_against_profile
from app.services.work_mode_filter import evaluate_work_mode_policy

router = APIRouter(prefix="/api/jobs", tags=["jobs"])

RECOMMENDED_MIN_SCORE = 60
REJECTED_MAX_LOW_FIT = 40

_FETCHED_WITHIN_DELTAS: dict[str, timedelta] = {
    "1h": timedelta(hours=1),
    "24h": timedelta(hours=24),
    "3d": timedelta(days=3),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
}


def _compute_rejection_info(
    rule_passed: bool,
    rule_reason: str,
    fit_score: int | None,
) -> tuple[bool, bool, str]:
    """İlanın 'Sana Uygun' veya 'Elenenler' havuzundaki durumunu hesaplar."""
    if not rule_passed:
        return False, True, rule_reason or "Konum ve çalışma şekli kriterine uymuyor."
    if fit_score is not None and fit_score < REJECTED_MAX_LOW_FIT:
        return (
            False,
            True,
            f"Uyum puanı düşük ({fit_score}/100 — {REJECTED_MAX_LOW_FIT} puan altı elendi).",
        )
    is_recommended = fit_score is None or fit_score >= RECOMMENDED_MIN_SCORE
    return is_recommended, False, ""


def _row_to_job_dict(row: Any) -> dict[str, Any]:
    rule_passed = bool(row["rule_passed"])
    rule_reason = str(row["rule_reason"])
    fit_score = row["fit_score"]
    is_recommended, is_rejected, rejection_reason = _compute_rejection_info(
        rule_passed, rule_reason, fit_score
    )
    return {
        "id": int(row["id"]),
        "source": str(row["source"]),
        "title": str(row["title"]),
        "company": str(row["company"]),
        "location_raw": str(row["location_raw"]),
        "url": str(row["url"]),
        "apply_url": str(row["apply_url"] or row["url"]),
        "description": str(row["description"]),
        "salary_raw": str(row["salary_raw"]),
        "posted_at": str(row["posted_at"]),
        "fetched_at": str(row["fetched_at"]),
        "work_mode": str(row["work_mode"]),
        "scope_category": str(row["scope_category"]),
        "rule_passed": rule_passed,
        "rule_reason": rule_reason,
        "is_recommended": is_recommended,
        "is_rejected": is_rejected,
        "rejection_reason": rejection_reason,
        "visa_or_relocation_flag": bool(row["visa_or_relocation_flag"]),
        "visa_note": str(row["visa_note"]),
        "fit_score": fit_score,
        "hire_probability_label": str(row["hire_probability_label"]),
        "fit_summary": str(row["fit_summary"]),
        "matched_skills": json.loads(row["matched_skills_json"] or "[]"),
        "missing_skills": json.loads(row["missing_skills_json"] or "[]"),
        "risk_note": str(row["risk_note"]),
        "scoring_engine": str(row["scoring_engine"]),
        "user_status": str(row["user_status"]),
        "user_notes": str(row["user_notes"]),
        "scored_at": str(row["scored_at"]),
    }


@router.get("")
def list_jobs(
    request: Request,
    scope: str = Query(default="all", max_length=40),
    work_mode: str = Query(default="all", max_length=20),
    status: str = Query(default="all_active", max_length=20),
    source: str = Query(default="all", max_length=30),
    fetched_within: Literal["all", "1h", "24h", "3d", "7d", "30d"] = Query(default="all"),
    min_score: int = Query(default=0, ge=0, le=100),
    hide_visa_restricted: bool = Query(default=False),
    q: str = Query(default="", max_length=120),
    sort: Literal["score_desc", "newest"] = Query(default="score_desc"),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """Çekilen ilanları 'Sana Uygun', 'Elenenler', 'İnceleme Bekleyen' ve kapsam filtreleriyle listeler."""
    db_path = getattr(request.app.state, "db_path", None)
    profile_path = getattr(request.app.state, "profile_path", None)
    has_active_profile = load_profile(profile_path) is not None

    where_clauses: list[str] = []
    params: list[Any] = []

    if status == "all_active":
        where_clauses.append("user_status != 'hidden'")
    elif status in {"new", "saved", "applied", "reviewed", "hidden"}:
        where_clauses.append("user_status = ?")
        params.append(status)

    if scope == "sana_uygun_new":
        where_clauses.append("rule_passed = 1 AND user_status = 'new'")
        if has_active_profile:
            where_clauses.append("COALESCE(fit_score, 0) >= ?")
            params.append(RECOMMENDED_MIN_SCORE)
    elif scope == "sana_uygun":
        where_clauses.append("rule_passed = 1")
        if has_active_profile:
            where_clauses.append("COALESCE(fit_score, 0) >= ?")
            params.append(RECOMMENDED_MIN_SCORE)
    elif scope == "rejected":
        where_clauses.append("(rule_passed = 0 OR (fit_score IS NOT NULL AND fit_score < ?))")
        params.append(REJECTED_MAX_LOW_FIT)
    elif scope == "pending_ai":
        where_clauses.append("scoring_engine != 'antigravity'")
    elif scope == "all_fetched":
        pass
    elif scope in {"kural_uygun", "all"}:
        if status in {"all_active", "new"}:
            where_clauses.append("rule_passed = 1")
    elif scope == "local_cities":
        where_clauses.append(
            "rule_passed = 1 AND scope_category IN ('local_office', 'local_hybrid')"
        )
    elif scope == "hybrid":
        where_clauses.append("rule_passed = 1 AND work_mode = 'hybrid'")
    elif scope in {"tr_remote", "global_remote", "tr_hybrid", "global_hybrid", "needs_review"}:
        where_clauses.append("rule_passed = 1 AND scope_category = ?")
        params.append(scope)

    if work_mode in {"in_office", "hybrid", "remote", "unknown"}:
        where_clauses.append("work_mode = ?")
        params.append(work_mode)

    if source != "all":
        where_clauses.append("source = ?")
        params.append(source)

    delta = _FETCHED_WITHIN_DELTAS.get(fetched_within)
    if delta is not None:
        cutoff_iso = (datetime.now(timezone.utc) - delta).replace(microsecond=0).isoformat()
        where_clauses.append("fetched_at >= ?")
        params.append(cutoff_iso)

    if min_score > 0:
        where_clauses.append("COALESCE(fit_score, 0) >= ?")
        params.append(min_score)

    if hide_visa_restricted:
        where_clauses.append("visa_or_relocation_flag = 0")

    search_q = q.strip()
    if search_q:
        like_term = f"%{search_q}%"
        where_clauses.append(
            "(title LIKE ? OR company LIKE ? OR location_raw LIKE ? OR description LIKE ?)"
        )
        params.extend([like_term, like_term, like_term, like_term])

    where_sql = " AND ".join(where_clauses) if where_clauses else "1=1"
    order_sql = (
        "COALESCE(fit_score, -1) DESC, fetched_at DESC, id DESC"
        if sort == "score_desc"
        else "fetched_at DESC, COALESCE(fit_score, -1) DESC, id DESC"
    )

    with get_conn(db_path) as conn:
        total_row = conn.execute(
            f"SELECT COUNT(*) AS cnt FROM jobs WHERE {where_sql}", params
        ).fetchone()
        rows = conn.execute(
            f"SELECT * FROM jobs WHERE {where_sql} ORDER BY {order_sql} LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()

        counts_row = conn.execute(
            """
            SELECT
                SUM(CASE WHEN rule_passed = 1 AND user_status != 'hidden' THEN 1 ELSE 0 END) AS all_active,
                SUM(CASE WHEN user_status != 'hidden' THEN 1 ELSE 0 END) AS all_fetched,
                SUM(CASE WHEN rule_passed = 1 AND user_status = 'new'
                         AND (? = 0 OR COALESCE(fit_score, 0) >= ?) THEN 1 ELSE 0 END) AS sana_uygun_new,
                SUM(CASE WHEN rule_passed = 1 AND user_status != 'hidden'
                         AND (? = 0 OR COALESCE(fit_score, 0) >= ?) THEN 1 ELSE 0 END) AS sana_uygun,
                SUM(CASE WHEN user_status != 'hidden'
                         AND scoring_engine != 'antigravity' THEN 1 ELSE 0 END) AS pending_ai,
                SUM(CASE WHEN user_status != 'hidden'
                         AND (rule_passed = 0 OR (fit_score IS NOT NULL AND fit_score < ?)) THEN 1 ELSE 0 END) AS rejected,
                SUM(CASE WHEN rule_passed = 1 AND user_status != 'hidden'
                         AND scope_category IN ('local_office', 'local_hybrid') THEN 1 ELSE 0 END) AS local_cities,
                SUM(CASE WHEN rule_passed = 1 AND user_status != 'hidden' AND scope_category = 'tr_remote' THEN 1 ELSE 0 END) AS tr_remote,
                SUM(CASE WHEN rule_passed = 1 AND user_status != 'hidden' AND scope_category = 'global_remote' THEN 1 ELSE 0 END) AS global_remote,
                SUM(CASE WHEN rule_passed = 1 AND user_status != 'hidden' AND work_mode = 'hybrid' THEN 1 ELSE 0 END) AS hybrid,
                SUM(CASE WHEN rule_passed = 1 AND user_status != 'hidden' AND COALESCE(fit_score, 0) >= 75 THEN 1 ELSE 0 END) AS high_fit,
                SUM(CASE WHEN user_status = 'saved' THEN 1 ELSE 0 END) AS saved,
                SUM(CASE WHEN user_status = 'applied' THEN 1 ELSE 0 END) AS applied,
                SUM(CASE WHEN rule_passed = 0 THEN 1 ELSE 0 END) AS rejected_filtered_out
            FROM jobs
            """,
            (
                1 if has_active_profile else 0,
                RECOMMENDED_MIN_SCORE,
                1 if has_active_profile else 0,
                RECOMMENDED_MIN_SCORE,
                REJECTED_MAX_LOW_FIT,
            ),
        ).fetchone()

    counts = {k: int(counts_row[k] or 0) for k in counts_row.keys()}
    return {
        "items": [_row_to_job_dict(r) for r in rows],
        "total": int(total_row["cnt"]),
        "counts": counts,
    }


@router.get("/{job_id}")
def get_job_detail(job_id: int, request: Request) -> dict[str, Any]:
    """Tekil ilan detayını döner."""
    db_path = getattr(request.app.state, "db_path", None)
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="İlan bulunamadı.")
    return _row_to_job_dict(row)


@router.patch("/{job_id}/status")
def update_job_status(job_id: int, payload: JobStatusPatch, request: Request) -> dict[str, Any]:
    """Kullanıcının ilan üzerindeki durumunu (saved, applied, hidden, new) ve notunu günceller."""
    db_path = getattr(request.app.state, "db_path", None)
    with get_conn(db_path) as conn:
        existing = conn.execute("SELECT id, user_notes FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="İlan bulunamadı.")
        new_notes = payload.user_notes if payload.user_notes is not None else existing["user_notes"]
        conn.execute(
            "UPDATE jobs SET user_status = ?, user_notes = ?, updated_at = ? WHERE id = ?",
            (payload.user_status, new_notes, utc_now_iso(), job_id),
        )
        updated = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return _row_to_job_dict(updated)


@router.post("/import")
def import_manual_job(payload: ManualJobImportRequest, request: Request) -> dict[str, Any]:
    """Dışarıdan yapıştırılan tekil ilanı kurallara göre süzüp Aday Profiliyle ön eşleştirir."""
    db_path = getattr(request.app.state, "db_path", None)
    profile_path = getattr(request.app.state, "profile_path", None)
    profile = load_profile(profile_path)
    prof_hash = profile_fingerprint(profile) if profile else ""

    raw_job = RawJobListing(
        source="manual",
        title=payload.title.strip(),
        company=payload.company.strip(),
        location_raw=payload.location.strip(),
        url=payload.url.strip(),
        apply_url=payload.url.strip(),
        description=payload.description.strip(),
        posted_at=utc_now_iso(),
        source_work_type="" if payload.work_mode_hint == "unknown" else payload.work_mode_hint,
        source_is_remote=True if payload.work_mode_hint == "remote" else None,
    )

    with get_conn(db_path) as conn:
        cfg = conn.execute("SELECT * FROM search_configs WHERE id = 1").fetchone()
        cfg_keys = set(cfg.keys()) if cfg else set()
        target_cities = (
            json.loads(cfg["office_cities_json"]) if cfg and "office_cities_json" in cfg_keys else []
        )
        only_target = (
            bool(cfg["only_target_cities_in_office"])
            if cfg and "only_target_cities_in_office" in cfg_keys
            else True
        )
        decision = evaluate_work_mode_policy(
            raw_job,
            target_cities=target_cities,
            only_target_cities_in_office=only_target,
            include_hybrid=bool(cfg["include_hybrid"]) if cfg else True,
            include_global_remote=bool(cfg["include_global_remote"]) if cfg else True,
        )

        evaluation = None
        if profile:
            evaluation = score_job_against_profile(
                profile=profile,
                job=raw_job,
                detected_work_mode=decision.work_mode,
                visa_flag=decision.visa_or_relocation_flag,
                visa_note=decision.visa_note,
            )

        dedup_key = compute_dedup_key(raw_job)
        now_iso = utc_now_iso()
        conn.execute(
            """
            INSERT INTO jobs (
                dedup_key, external_id, source, title, company, location_raw, url, apply_url,
                description, posted_at, fetched_at, work_mode, scope_category, rule_passed,
                rule_reason, visa_or_relocation_flag, visa_note, fit_score, hire_probability_label,
                fit_summary, matched_skills_json, missing_skills_json, risk_note, scoring_engine,
                scored_profile_hash, scored_at, updated_at
            ) VALUES (?, ?, 'manual', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(dedup_key) DO UPDATE SET
                description = excluded.description,
                work_mode = excluded.work_mode,
                scope_category = excluded.scope_category,
                rule_passed = excluded.rule_passed,
                rule_reason = excluded.rule_reason,
                visa_or_relocation_flag = excluded.visa_or_relocation_flag,
                visa_note = excluded.visa_note,
                fit_score = excluded.fit_score,
                hire_probability_label = excluded.hire_probability_label,
                fit_summary = excluded.fit_summary,
                matched_skills_json = excluded.matched_skills_json,
                missing_skills_json = excluded.missing_skills_json,
                risk_note = excluded.risk_note,
                scoring_engine = excluded.scoring_engine,
                scored_profile_hash = excluded.scored_profile_hash,
                scored_at = excluded.scored_at,
                updated_at = excluded.updated_at
            """,
            (
                dedup_key,
                dedup_key,
                raw_job.title,
                raw_job.company,
                raw_job.location_raw,
                raw_job.url,
                raw_job.apply_url,
                raw_job.description,
                now_iso,
                now_iso,
                decision.work_mode,
                decision.scope_category,
                1 if decision.rule_passed else 0,
                decision.rule_reason,
                1 if decision.visa_or_relocation_flag else 0,
                decision.visa_note,
                evaluation.fit_score if evaluation else None,
                evaluation.hire_probability_label if evaluation else "",
                evaluation.fit_summary if evaluation else "",
                json.dumps(evaluation.matched_skills if evaluation else [], ensure_ascii=False),
                json.dumps(evaluation.missing_skills if evaluation else [], ensure_ascii=False),
                evaluation.risk_note if evaluation else "",
                evaluation.scoring_engine if evaluation else "",
                prof_hash if evaluation else "",
                now_iso if evaluation else "",
                now_iso,
            ),
        )
        saved = conn.execute("SELECT * FROM jobs WHERE dedup_key = ?", (dedup_key,)).fetchone()
    return _row_to_job_dict(saved)


@router.post("/rescore")
def rescore_jobs(request: Request, force_all: bool = False) -> dict[str, Any]:
    """İlanları güncel Aday Profili (profile.json) ile ön eşleştirir; Antigravity onaylıları korur."""
    db_path = getattr(request.app.state, "db_path", None)
    profile_path = getattr(request.app.state, "profile_path", None)
    profile = load_profile(profile_path)
    if not profile:
        raise HTTPException(
            status_code=400,
            detail="Ön eşleştirme için önce data/profile.json aday profilini oluşturun.",
        )
    prof_hash = profile_fingerprint(profile)

    with get_conn(db_path) as conn:
        if force_all:
            rows = conn.execute(
                "SELECT * FROM jobs WHERE user_status != 'hidden' ORDER BY fetched_at DESC LIMIT 200"
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM jobs
                WHERE user_status != 'hidden' AND scoring_engine != 'antigravity'
                ORDER BY fetched_at DESC
                LIMIT 200
                """
            ).fetchall()

        rescored = 0
        now_iso = utc_now_iso()
        for row in rows:
            raw_job = RawJobListing(
                external_id=str(row["external_id"]),
                source=str(row["source"]),
                title=str(row["title"]),
                company=str(row["company"]),
                location_raw=str(row["location_raw"]),
                url=str(row["url"]),
                apply_url=str(row["apply_url"]),
                description=str(row["description"]),
                posted_at=str(row["posted_at"]),
            )
            eval_res = score_job_against_profile(
                profile=profile,
                job=raw_job,
                detected_work_mode=row["work_mode"],
                visa_flag=bool(row["visa_or_relocation_flag"]),
                visa_note=str(row["visa_note"]),
            )
            conn.execute(
                """
                UPDATE jobs
                SET fit_score = ?, hire_probability_label = ?, fit_summary = ?,
                    matched_skills_json = ?, missing_skills_json = ?, risk_note = ?,
                    scoring_engine = 'profile_prematch', scored_profile_hash = ?,
                    scored_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    eval_res.fit_score,
                    eval_res.hire_probability_label,
                    eval_res.fit_summary,
                    json.dumps(eval_res.matched_skills, ensure_ascii=False),
                    json.dumps(eval_res.missing_skills, ensure_ascii=False),
                    eval_res.risk_note,
                    prof_hash,
                    now_iso,
                    now_iso,
                    int(row["id"]),
                ),
            )
            rescored += 1

    return {"rescored": rescored}


@router.post("/import-evaluations")
def import_antigravity_evaluations(
    payload: AntigravityEvaluationBatch,
    request: Request,
) -> dict[str, Any]:
    """Antigravity tarafından üretilen toplu ilan değerlendirmelerini veritabanına aktarır."""
    db_path = getattr(request.app.state, "db_path", None)
    profile_path = getattr(request.app.state, "profile_path", None)
    return apply_antigravity_evaluations(payload, db_path=db_path, profile_path=profile_path)
