"""Çoklu kaynak ilan toplama, kural filtresi, tekilleştirme ve profil ön eşleştirme akışı."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from app.db import DEFAULT_KEYWORDS, DEFAULT_OFFICE_CITIES, DEFAULT_SOURCES, get_conn, utc_now_iso
from app.models import RawJobListing
from app.services.profile_store import load_profile, profile_fingerprint
from app.services.scorer import score_job_against_profile
from app.services.scrapers import redact_secrets_in_error
from app.services.scrapers.jobspy_source import fetch_jobspy_jobs
from app.services.scrapers.linkedin_source import (
    enrich_linkedin_job_descriptions,
    fetch_linkedin_search_cards,
)
from app.services.scrapers.remote_apis import (
    fetch_arbeitnow_jobs,
    fetch_himalayas_jobs,
    fetch_remotive_jobs,
)
from app.services.work_mode_filter import evaluate_work_mode_policy, fold_text

logger = logging.getLogger(__name__)

_SCAN_LOCK = asyncio.Lock()
_TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "trk",
    "refid",
    "trackingid",
}


def canonicalize_url(raw_url: str) -> str:
    """İzleme parametrelerini temizleyip kararlı bir URL üretir."""
    if not raw_url:
        return ""
    try:
        parsed = urlparse(raw_url.strip())
        clean_query = [
            (k, v)
            for k, v in parse_qsl(parsed.query, keep_blank_values=False)
            if k.lower() not in _TRACKING_PARAMS
        ]
        cleaned = parsed._replace(query=urlencode(clean_query), fragment="")
        return urlunparse(cleaned).rstrip("/")
    except Exception:
        return raw_url.strip()


def compute_dedup_key(job: RawJobListing) -> str:
    """İlanlar için kararlı tekilleştirme anahtarı üretir."""
    canon_url = canonicalize_url(job.url or job.apply_url)
    if canon_url:
        base = f"{job.source}|{canon_url}"
    else:
        base = "|".join([
            fold_text(job.source),
            fold_text(job.company),
            fold_text(job.title),
            fold_text(job.location_raw),
        ])
    return hashlib.sha256(base.encode("utf-8")).hexdigest()[:32]


def is_scan_locked() -> bool:
    """Aktif bir tarama kilidi olup olmadığını döner."""
    return _SCAN_LOCK.locked()


def _load_search_config(db_path: Path | None) -> dict[str, Any]:
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT * FROM search_configs WHERE id = 1").fetchone()
    if not row:
        return {
            "keywords": list(DEFAULT_KEYWORDS),
            "sources": list(DEFAULT_SOURCES),
            "office_cities": list(DEFAULT_OFFICE_CITIES),
            "hours_old": 720,
            "local_days": 30,
            "tr_days": 30,
            "global_days": 30,
            "max_results_per_query": 25,
            "include_global_remote": True,
            "include_hybrid": True,
            "only_target_cities_in_office": True,
        }
    row_keys = set(row.keys())
    return {
        "keywords": json.loads(row["keywords_json"]),
        "sources": json.loads(row["sources_json"]),
        "office_cities": json.loads(row["office_cities_json"]) if "office_cities_json" in row_keys else list(DEFAULT_OFFICE_CITIES),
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


def _clean_description(raw: str) -> str:
    text = re.sub(r"\n{3,}", "\n\n", (raw or "").strip())
    return text[:25_000]


async def execute_scan_run(
    scan_id: int,
    db_path: Path | None = None,
    profile_path: Path | None = None,
) -> dict[str, Any]:
    """Arka planda çalışan tekil ilan toplama, kural filtresi ve ön eşleştirme akışı."""
    async with _SCAN_LOCK:
        try:
            return await _run_locked_scan_body(
                scan_id=scan_id,
                db_path=db_path,
                profile_path=profile_path,
            )
        except Exception as exc:
            err_msg = redact_secrets_in_error(f"{type(exc).__name__}: {exc}")[:200]
            logger.exception("Tarama akışı beklenmeyen hata ile durdu (scan_id=%s): %s", scan_id, err_msg)
            try:
                with get_conn(db_path) as conn:
                    conn.execute(
                        """
                        UPDATE scan_runs
                        SET finished_at = ?, status = 'failed', error_message = ?
                        WHERE id = ?
                        """,
                        (utc_now_iso(), err_msg, scan_id),
                    )
            except Exception as db_exc:
                logger.error("Başarısız tarama kaydı güncellenemedi (scan_id=%s): %s", scan_id, db_exc)
            return {
                "scan_id": scan_id,
                "status": "failed",
                "fetched_count": 0,
                "rule_passed_count": 0,
                "scored_count": 0,
                "sources_summary": {},
                "error_message": err_msg,
            }


async def _run_locked_scan_body(
    scan_id: int,
    db_path: Path | None = None,
    profile_path: Path | None = None,
) -> dict[str, Any]:
    profile = load_profile(profile_path)
    prof_hash = profile_fingerprint(profile) if profile else ""
    config = _load_search_config(db_path)
    keywords: list[str] = config["keywords"]
    sources: list[str] = config["sources"]
    office_cities: list[str] = config["office_cities"]
    hours_old: int = config["hours_old"]
    local_days: int = config["local_days"]
    tr_days: int = config["tr_days"]
    global_days: int = config["global_days"]
    max_results: int = config["max_results_per_query"]

    sources_summary: dict[str, dict[str, Any]] = {}
    all_listings: list[RawJobListing] = []

    async_tasks: list[tuple[str, Any]] = []
    if "himalayas" in sources and config["include_global_remote"]:
        async_tasks.append(("himalayas", fetch_himalayas_jobs(keywords, limit_per_query=min(max_results, 20))))
    if "remotive" in sources and config["include_global_remote"]:
        async_tasks.append(("remotive", fetch_remotive_jobs(keywords, limit=max(40, max_results * 2))))
    if "arbeitnow" in sources and (config["include_global_remote"] or config["include_hybrid"]):
        async_tasks.append(("arbeitnow", fetch_arbeitnow_jobs(keywords, limit=max(50, max_results * 3))))

    linkedin_future = None
    if "linkedin" in sources:
        linkedin_future = asyncio.to_thread(
            fetch_linkedin_search_cards,
            keywords=keywords,
            office_cities=office_cities,
            local_days=local_days,
            tr_days=tr_days,
            global_days=global_days,
            include_hybrid=config["include_hybrid"],
            include_global_remote=config["include_global_remote"],
            max_results_per_query=max_results,
        )

    jobspy_sites = [s for s in sources if s == "indeed"]
    jobspy_future = None
    if jobspy_sites:
        jobspy_future = asyncio.to_thread(
            fetch_jobspy_jobs,
            sites=jobspy_sites,
            keywords=keywords,
            office_cities=office_cities,
            hours_old=hours_old,
            results_wanted=max_results,
            include_global_remote=config["include_global_remote"],
            local_days=local_days,
            tr_days=tr_days,
            global_days=global_days,
        )

    if async_tasks:
        outcomes = await asyncio.gather(*(t[1] for t in async_tasks), return_exceptions=True)
        for (src_name, _), outcome in zip(async_tasks, outcomes):
            if isinstance(outcome, Exception):
                logger.warning(
                    "Kaynak tarama hatası (%s): %s",
                    src_name,
                    redact_secrets_in_error(str(outcome)),
                )
                sources_summary[src_name] = {
                    "fetched": 0,
                    "passed": 0,
                    "error": f"Bağlantı hatası: {type(outcome).__name__}",
                }
            else:
                all_listings.extend(outcome)
                sources_summary[src_name] = {"fetched": len(outcome), "passed": 0, "error": ""}

    if linkedin_future is not None:
        try:
            li_listings, li_meta = await linkedin_future
            all_listings.extend(li_listings)
            sources_summary["linkedin"] = li_meta
        except Exception as exc:
            masked_err = redact_secrets_in_error(str(exc))
            logger.warning("LinkedIn arama hatası: %s", masked_err)
            sources_summary["linkedin"] = {"fetched": 0, "passed": 0, "error": masked_err[:180]}

    if jobspy_future is not None:
        try:
            jobspy_listings, jobspy_meta = await jobspy_future
            all_listings.extend(jobspy_listings)
            for site_name, site_info in jobspy_meta.items():
                sources_summary[site_name] = site_info
        except Exception as exc:
            masked_err = redact_secrets_in_error(str(exc))
            logger.warning("Indeed/JobSpy genel hatası: %s", masked_err)
            for site_name in jobspy_sites:
                sources_summary[site_name] = {"fetched": 0, "passed": 0, "error": masked_err[:180]}

    now_iso = utc_now_iso()
    fetched_total = len(all_listings)
    passed_total = 0
    scored_total = 0

    touched: dict[int, tuple[RawJobListing, Any, bool, bool, str]] = {}
    items_by_ext: dict[str, RawJobListing] = {}

    with get_conn(db_path) as conn:
        for item in all_listings:
            if item.source == "linkedin" and item.external_id:
                items_by_ext[item.external_id] = item
            dedup_key = compute_dedup_key(item)
            decision = evaluate_work_mode_policy(
                item,
                target_cities=office_cities,
                only_target_cities_in_office=config["only_target_cities_in_office"],
                include_hybrid=config["include_hybrid"],
                include_global_remote=config["include_global_remote"],
            )
            if decision.rule_passed:
                passed_total += 1
                if item.source in sources_summary:
                    sources_summary[item.source]["passed"] = (
                        sources_summary[item.source].get("passed", 0) + 1
                    )

            existing = conn.execute(
                "SELECT id, fit_score, scoring_engine, scored_profile_hash, description FROM jobs WHERE dedup_key = ?",
                (dedup_key,),
            ).fetchone()

            clean_desc = _clean_description(item.description)
            if existing:
                old_desc = str(existing["description"] or "")
                effective_desc = clean_desc or old_desc
                is_ai_done = str(existing["scoring_engine"]) == "antigravity"
                if not is_ai_done:
                    conn.execute(
                        """
                        UPDATE jobs
                        SET fetched_at = ?,
                            url = CASE WHEN ? != '' THEN ? ELSE url END,
                            apply_url = CASE WHEN ? != '' THEN ? ELSE apply_url END,
                            description = ?,
                            work_mode = ?,
                            scope_category = ?,
                            rule_passed = ?,
                            rule_reason = ?,
                            visa_or_relocation_flag = ?,
                            visa_note = ?,
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            now_iso,
                            item.url,
                            item.url,
                            item.apply_url,
                            item.apply_url,
                            effective_desc,
                            decision.work_mode,
                            decision.scope_category,
                            1 if decision.rule_passed else 0,
                            decision.rule_reason,
                            1 if decision.visa_or_relocation_flag else 0,
                            decision.visa_note,
                            now_iso,
                            existing["id"],
                        ),
                    )
                else:
                    conn.execute(
                        "UPDATE jobs SET fetched_at = ?, updated_at = ? WHERE id = ?",
                        (now_iso, now_iso, existing["id"]),
                    )
                job_id = int(existing["id"])
                needs_prematch = (
                    profile is not None
                    and not is_ai_done
                    and (
                        existing["fit_score"] is None
                        or str(existing["scored_profile_hash"]) != prof_hash
                        or (not old_desc and bool(effective_desc))
                    )
                )
            else:
                effective_desc = clean_desc
                is_ai_done = False
                cur = conn.execute(
                    """
                    INSERT INTO jobs (
                        dedup_key, external_id, source, title, company, location_raw, country, city,
                        url, apply_url, description, salary_raw, posted_at, fetched_at,
                        work_mode, scope_category, rule_passed, rule_reason,
                        visa_or_relocation_flag, visa_note, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        dedup_key,
                        item.external_id,
                        item.source,
                        item.title,
                        item.company,
                        item.location_raw,
                        item.country,
                        item.city,
                        item.url,
                        item.apply_url,
                        clean_desc,
                        item.salary_raw,
                        item.posted_at,
                        now_iso,
                        decision.work_mode,
                        decision.scope_category,
                        1 if decision.rule_passed else 0,
                        decision.rule_reason,
                        1 if decision.visa_or_relocation_flag else 0,
                        decision.visa_note,
                        now_iso,
                    ),
                )
                job_id = int(cur.lastrowid)
                needs_prematch = profile is not None

            touched[job_id] = (item, decision, is_ai_done, needs_prematch, effective_desc)

        missing_detail_rows = []
        if "linkedin" in sources:
            missing_detail_rows = conn.execute(
                """
                SELECT id, external_id, title, company, location_raw, country, city,
                       url, apply_url, salary_raw, posted_at, work_mode, rule_passed, scoring_engine
                FROM jobs
                WHERE source = 'linkedin'
                  AND description = ''
                  AND user_status != 'hidden'
                  AND scoring_engine != 'antigravity'
                ORDER BY rule_passed DESC,
                         CASE
                           WHEN scope_category LIKE 'local_%' THEN 0
                           WHEN scope_category LIKE 'tr_%' THEN 1
                           ELSE 2
                         END,
                         fetched_at DESC
                LIMIT 12
                """
            ).fetchall()

    if "linkedin" in sources and missing_detail_rows:
        target_ids = [
            str(r["external_id"])
            for r in missing_detail_rows
            if str(r["external_id"]).isdigit()
        ]
        if target_ids:
            enriched_map, li_detail_warn = await asyncio.to_thread(
                enrich_linkedin_job_descriptions,
                target_ids,
                12,
            )
            if li_detail_warn:
                prev_err = sources_summary.get("linkedin", {}).get("error", "")
                sources_summary.setdefault("linkedin", {"fetched": 0, "passed": 0, "error": ""})
                sources_summary["linkedin"]["error"] = (
                    f"{prev_err} · {li_detail_warn}".strip(" ·")
                )

            if enriched_map:
                with get_conn(db_path) as conn:
                    for row in missing_detail_rows:
                        ext_id = str(row["external_id"])
                        detail = enriched_map.get(ext_id)
                        if not detail:
                            continue
                        new_desc = _clean_description(detail.get("description", ""))
                        new_apply = detail.get("apply_url") or str(row["apply_url"])
                        if not new_desc and not new_apply:
                            continue

                        base_item = items_by_ext.get(ext_id)
                        if base_item is None:
                            wm = str(row["work_mode"])
                            base_item = RawJobListing(
                                external_id=ext_id,
                                source="linkedin",
                                title=str(row["title"]),
                                company=str(row["company"]),
                                location_raw=str(row["location_raw"]),
                                country=str(row["country"]),
                                city=str(row["city"]),
                                url=str(row["url"]),
                                apply_url=new_apply,
                                description=new_desc,
                                salary_raw=str(row["salary_raw"]),
                                posted_at=str(row["posted_at"]),
                                source_is_remote=True if wm == "remote" else (False if wm == "hybrid" else None),
                                source_work_type=wm if wm in {"remote", "hybrid"} else "",
                            )
                        else:
                            base_item = base_item.model_copy(
                                update={"description": new_desc, "apply_url": new_apply}
                            )

                        new_decision = evaluate_work_mode_policy(
                            base_item,
                            target_cities=office_cities,
                            only_target_cities_in_office=config["only_target_cities_in_office"],
                            include_hybrid=config["include_hybrid"],
                            include_global_remote=config["include_global_remote"],
                        )
                        old_passed = int(row["rule_passed"])
                        new_passed_int = 1 if new_decision.rule_passed else 0
                        job_id = int(row["id"])

                        if job_id in touched and old_passed != new_passed_int:
                            delta = new_passed_int - old_passed
                            passed_total = max(0, passed_total + delta)
                            if "linkedin" in sources_summary:
                                sources_summary["linkedin"]["passed"] = max(
                                    0, sources_summary["linkedin"].get("passed", 0) + delta
                                )

                        conn.execute(
                            """
                            UPDATE jobs
                            SET description = ?,
                                apply_url = CASE WHEN ? != '' THEN ? ELSE apply_url END,
                                work_mode = ?,
                                scope_category = ?,
                                rule_passed = ?,
                                rule_reason = ?,
                                visa_or_relocation_flag = ?,
                                visa_note = ?,
                                updated_at = ?
                            WHERE id = ? AND scoring_engine != 'antigravity'
                            """,
                            (
                                new_desc,
                                new_apply,
                                new_apply,
                                new_decision.work_mode,
                                new_decision.scope_category,
                                new_passed_int,
                                new_decision.rule_reason,
                                1 if new_decision.visa_or_relocation_flag else 0,
                                new_decision.visa_note,
                                now_iso,
                                job_id,
                            ),
                        )
                        touched[job_id] = (
                            base_item,
                            new_decision,
                            False,
                            profile is not None,
                            new_desc,
                        )

    if profile is not None and touched:
        with get_conn(db_path) as conn:
            for job_id, (item, decision, is_ai_done, needs_prematch, effective_desc) in touched.items():
                if not needs_prematch or is_ai_done:
                    continue
                scored_item = item.model_copy(update={"description": effective_desc})
                prematch = score_job_against_profile(
                    profile=profile,
                    job=scored_item,
                    detected_work_mode=decision.work_mode,
                    visa_flag=decision.visa_or_relocation_flag,
                    visa_note=decision.visa_note,
                )
                conn.execute(
                    """
                    UPDATE jobs
                    SET fit_score = ?, hire_probability_label = ?, fit_summary = ?,
                        matched_skills_json = ?, missing_skills_json = ?, risk_note = ?,
                        scoring_engine = 'profile_prematch', scored_profile_hash = ?,
                        scored_at = ?, updated_at = ?
                    WHERE id = ? AND scoring_engine != 'antigravity'
                    """,
                    (
                        prematch.fit_score,
                        prematch.hire_probability_label,
                        prematch.fit_summary,
                        json.dumps(prematch.matched_skills, ensure_ascii=False),
                        json.dumps(prematch.missing_skills, ensure_ascii=False),
                        prematch.risk_note,
                        prof_hash,
                        now_iso,
                        now_iso,
                        job_id,
                    ),
                )
                scored_total += 1

    has_errors = any(bool(v.get("error")) for v in sources_summary.values())
    final_status = "completed" if not has_errors else ("partial" if fetched_total > 0 else "failed")
    error_summary = redact_secrets_in_error(
        "; ".join(f"{k}: {v['error']}" for k, v in sources_summary.items() if v.get("error"))
    )

    with get_conn(db_path) as conn:
        conn.execute(
            """
            UPDATE scan_runs
            SET finished_at = ?, status = ?, sources_summary_json = ?,
                fetched_count = ?, rule_passed_count = ?, scored_count = ?, error_message = ?
            WHERE id = ?
            """,
            (
                utc_now_iso(),
                final_status,
                json.dumps(sources_summary, ensure_ascii=False),
                fetched_total,
                passed_total,
                scored_total,
                error_summary,
                scan_id,
            ),
        )

    return {
        "scan_id": scan_id,
        "status": final_status,
        "fetched_count": fetched_total,
        "rule_passed_count": passed_total,
        "scored_count": scored_total,
        "sources_summary": sources_summary,
    }
