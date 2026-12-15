"""Antigravity tarafından üretilen derin ilan değerlendirmelerini veritabanına uygular."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.db import get_conn, utc_now_iso
from app.models import AntigravityEvaluationBatch, RawJobListing
from app.services.profile_store import load_profile, profile_fingerprint
from app.services.scorer import score_to_label
from app.services.work_mode_filter import evaluate_work_mode_policy, is_turkey, matches_target_cities


def _scope_for_override(
    work_mode: str,
    location_raw: str,
    target_cities: list[str] | None = None,
) -> str:
    in_target = matches_target_cities(location_raw, target_cities=target_cities)
    in_tr = is_turkey(location_raw)
    if work_mode == "in_office":
        return "local_office" if in_target else "rejected_location"
    if work_mode == "hybrid":
        if in_target:
            return "local_hybrid"
        return "tr_hybrid" if in_tr else "global_hybrid"
    if work_mode == "remote":
        return "tr_remote" if in_tr else "global_remote"
    return "local_office" if in_target else "needs_review"


def apply_antigravity_evaluations(
    batch: AntigravityEvaluationBatch,
    db_path: Path | None = None,
    profile_path: Path | None = None,
) -> dict[str, Any]:
    """Antigravity değerlendirme listesini atomik olarak jobs.db içine işler."""
    profile = load_profile(profile_path)
    prof_hash = profile_fingerprint(profile) if profile else "antigravity"
    now_iso = utc_now_iso()

    updated = 0
    not_found: list[int] = []
    sana_uygun_count = 0
    rejected_count = 0

    with get_conn(db_path) as conn:
        cfg = conn.execute("SELECT office_cities_json, only_target_cities_in_office FROM search_configs WHERE id = 1").fetchone()
        target_cities = json.loads(cfg["office_cities_json"]) if cfg else []
        only_target_cities = bool(cfg["only_target_cities_in_office"]) if cfg else True

        for item in batch.evaluations:
            row = conn.execute(
                "SELECT id, location_raw, work_mode, scope_category, rule_passed, rule_reason, visa_or_relocation_flag, visa_note FROM jobs WHERE id = ?",
                (item.job_id,),
            ).fetchone()
            if not row:
                not_found.append(item.job_id)
                continue

            new_work_mode = item.work_mode_override or str(row["work_mode"])
            if item.work_mode_override:
                new_scope = _scope_for_override(
                    new_work_mode,
                    str(row["location_raw"]),
                    target_cities=target_cities,
                )
                if new_work_mode == "in_office" and not only_target_cities:
                    new_scope = "local_office"
            else:
                new_scope = str(row["scope_category"])

            if item.rule_passed_override is not None:
                new_rule_passed = 1 if item.rule_passed_override else 0
            elif new_scope == "rejected_location":
                new_rule_passed = 0
            elif item.work_mode_override and new_scope in {
                "local_office",
                "local_hybrid",
                "tr_hybrid",
                "global_hybrid",
                "tr_remote",
                "global_remote",
            }:
                new_rule_passed = 1
            else:
                new_rule_passed = int(row["rule_passed"])

            if item.rule_reason_override is not None:
                new_rule_reason = item.rule_reason_override
            elif item.work_mode_override and new_scope == "rejected_location":
                new_rule_reason = (
                    f"Ofisten çalışma yalnızca hedef şehirler ({', '.join(target_cities)}) için kabul edilir."
                    if target_cities
                    else "Hedef ofis şehri seçilmediği için ofisten çalışma elendi."
                )
            elif item.work_mode_override and new_rule_passed == 1 and int(row["rule_passed"]) == 0:
                new_rule_reason = f"Antigravity çalışma şekli doğrulaması ({new_work_mode}) ile kurala uygun."
            else:
                new_rule_reason = str(row["rule_reason"])

            new_visa_flag = (
                (1 if item.visa_or_relocation_flag else 0)
                if item.visa_or_relocation_flag is not None
                else int(row["visa_or_relocation_flag"])
            )
            new_visa_note = item.visa_note if item.visa_note is not None else str(row["visa_note"])

            label = score_to_label(item.fit_score)
            conn.execute(
                """
                UPDATE jobs
                SET fit_score = ?,
                    hire_probability_label = ?,
                    fit_summary = ?,
                    matched_skills_json = ?,
                    missing_skills_json = ?,
                    risk_note = ?,
                    scoring_engine = 'antigravity',
                    scored_profile_hash = ?,
                    work_mode = ?,
                    scope_category = ?,
                    rule_passed = ?,
                    rule_reason = ?,
                    visa_or_relocation_flag = ?,
                    visa_note = ?,
                    scored_at = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    item.fit_score,
                    label,
                    item.fit_summary.strip(),
                    json.dumps(item.matched_skills, ensure_ascii=False),
                    json.dumps(item.missing_skills, ensure_ascii=False),
                    item.risk_note.strip(),
                    prof_hash,
                    new_work_mode,
                    new_scope,
                    new_rule_passed,
                    new_rule_reason,
                    new_visa_flag,
                    new_visa_note,
                    now_iso,
                    now_iso,
                    item.job_id,
                ),
            )
            updated += 1
            if new_rule_passed == 0 or item.fit_score < 40:
                rejected_count += 1
            elif item.fit_score >= 60:
                sana_uygun_count += 1

    return {
        "updated": updated,
        "not_found": not_found,
        "sana_uygun": sana_uygun_count,
        "rejected": rejected_count,
    }


def reclassify_jobs_for_settings(
    conn: Any,
    office_cities: list[str],
    only_target_cities_in_office: bool,
    include_hybrid: bool,
    include_global_remote: bool,
    now_iso: str,
) -> int:
    """Şehir veya kapsam kuralları değiştiğinde Antigravity dışındaki ilanları yeniden sınıflandırır."""
    rows = conn.execute(
        """
        SELECT id, source, title, company, location_raw, country, city, url, apply_url,
               description, salary_raw, posted_at, work_mode
        FROM jobs
        WHERE scoring_engine != 'antigravity'
        """
    ).fetchall()
    updated = 0
    for row in rows:
        wm = str(row["work_mode"])
        raw = RawJobListing(
            source=str(row["source"]),
            title=str(row["title"]),
            company=str(row["company"]),
            location_raw=str(row["location_raw"]),
            country=str(row["country"]),
            city=str(row["city"]),
            url=str(row["url"]),
            apply_url=str(row["apply_url"]),
            description=str(row["description"]),
            salary_raw=str(row["salary_raw"]),
            posted_at=str(row["posted_at"]),
            source_is_remote=True if wm == "remote" else (False if wm == "hybrid" else None),
            source_work_type=wm if wm in {"remote", "hybrid", "in_office"} else "",
        )
        decision = evaluate_work_mode_policy(
            raw,
            target_cities=office_cities,
            only_target_cities_in_office=only_target_cities_in_office,
            include_hybrid=include_hybrid,
            include_global_remote=include_global_remote,
        )
        conn.execute(
            """
            UPDATE jobs
            SET work_mode = ?, scope_category = ?, rule_passed = ?, rule_reason = ?,
                visa_or_relocation_flag = ?, visa_note = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                decision.work_mode,
                decision.scope_category,
                1 if decision.rule_passed else 0,
                decision.rule_reason,
                1 if decision.visa_or_relocation_flag else 0,
                decision.visa_note,
                now_iso,
                int(row["id"]),
            ),
        )
        updated += 1
    return updated
