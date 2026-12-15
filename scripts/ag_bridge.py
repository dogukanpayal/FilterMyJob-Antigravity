"""Antigravity ile FilterMyJob yerel veritabanı (jobs.db) arasındaki CLI köprüsü."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import sys
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from app.config import DATA_DIR, settings
from app.db import (
    DEFAULT_KEYWORDS,
    DEFAULT_OFFICE_CITIES,
    DEFAULT_SOURCES,
    get_conn,
    init_db,
    utc_now_iso,
)
from app.models import AntigravityEvaluationBatch, CandidateProfile
from app.services.evaluations import apply_antigravity_evaluations, reclassify_jobs_for_settings
from app.services.pipeline import execute_scan_run
from app.services.profile_store import load_profile, save_profile


def _parse_bool_flag(raw: str | None) -> bool | None:
    if raw is None:
        return None
    val = raw.strip().lower()
    if val in {"1", "true", "evet", "yes", "on"}:
        return True
    if val in {"0", "false", "hayir", "hayır", "no", "off"}:
        return False
    raise ValueError(f"Geçersiz mantıksal değer: {raw}")


def _split_csv_arg(raw: str | None) -> list[str] | None:
    if raw is None:
        return None
    return [s.strip() for s in raw.split(",") if s.strip()]


def cmd_config(
    db_path: Path,
    local_days: int | None = None,
    tr_days: int | None = None,
    global_days: int | None = None,
    all_days: int | None = None,
    sources: list[str] | None = None,
    keywords: list[str] | None = None,
    office_cities: list[str] | None = None,
    limit: int | None = None,
    only_target_cities_in_office: bool | None = None,
    include_hybrid: bool | None = None,
    include_global_remote: bool | None = None,
) -> dict[str, Any]:
    """Hedef şehirleri, bölge gün sürelerini, kaynakları ve kapsam kurallarını okur/günceller."""
    init_db(db_path)
    if all_days is not None:
        local_days = local_days if local_days is not None else all_days
        tr_days = tr_days if tr_days is not None else all_days
        global_days = global_days if global_days is not None else all_days

    with get_conn(db_path) as conn:
        row = conn.execute("SELECT * FROM search_configs WHERE id = 1").fetchone()
        keys = set(row.keys())
        cur_keywords = json.loads(row["keywords_json"]) if row else list(DEFAULT_KEYWORDS)
        cur_sources = json.loads(row["sources_json"]) if row else list(DEFAULT_SOURCES)
        cur_cities = (
            json.loads(row["office_cities_json"])
            if row and "office_cities_json" in keys
            else list(DEFAULT_OFFICE_CITIES)
        )
        cur_local = int(row["local_days"]) if row and "local_days" in keys else 30
        cur_tr = int(row["tr_days"]) if row and "tr_days" in keys else 30
        cur_global = int(row["global_days"]) if row and "global_days" in keys else 30
        cur_max = int(row["max_results_per_query"]) if row else 25
        cur_only_target = (
            bool(row["only_target_cities_in_office"])
            if row and "only_target_cities_in_office" in keys
            else True
        )
        cur_hybrid = bool(row["include_hybrid"]) if row else True
        cur_global_remote = bool(row["include_global_remote"]) if row else True

        new_keywords = keywords if keywords else cur_keywords
        new_sources = sources if sources else cur_sources
        new_cities = office_cities if office_cities is not None else cur_cities
        new_local = max(1, min(30, local_days)) if local_days is not None else cur_local
        new_tr = max(1, min(30, tr_days)) if tr_days is not None else cur_tr
        new_global = max(1, min(30, global_days)) if global_days is not None else cur_global
        new_max = max(5, min(100, limit)) if limit is not None else cur_max
        new_only_target = (
            only_target_cities_in_office
            if only_target_cities_in_office is not None
            else cur_only_target
        )
        new_hybrid = include_hybrid if include_hybrid is not None else cur_hybrid
        new_global_remote = (
            include_global_remote if include_global_remote is not None else cur_global_remote
        )
        new_hours = max(new_local, new_tr, new_global) * 24

        changed = any(
            x is not None
            for x in (
                local_days,
                tr_days,
                global_days,
                sources,
                keywords,
                office_cities,
                limit,
                only_target_cities_in_office,
                include_hybrid,
                include_global_remote,
            )
        )
        if changed:
            now_iso = utc_now_iso()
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
                    json.dumps(new_keywords, ensure_ascii=False),
                    json.dumps(new_sources, ensure_ascii=False),
                    json.dumps(new_cities, ensure_ascii=False),
                    new_hours,
                    new_local,
                    new_tr,
                    new_global,
                    new_max,
                    1 if new_global_remote else 0,
                    1 if new_hybrid else 0,
                    1 if new_only_target else 0,
                    now_iso,
                ),
            )
            if any(
                x is not None
                for x in (
                    office_cities,
                    only_target_cities_in_office,
                    include_hybrid,
                    include_global_remote,
                )
            ):
                reclassify_jobs_for_settings(
                    conn=conn,
                    office_cities=new_cities,
                    only_target_cities_in_office=new_only_target,
                    include_hybrid=new_hybrid,
                    include_global_remote=new_global_remote,
                    now_iso=now_iso,
                )

    return {
        "keywords": new_keywords,
        "sources": new_sources,
        "office_cities": new_cities,
        "local_days": new_local,
        "tr_days": new_tr,
        "global_days": new_global,
        "max_results_per_query": new_max,
        "only_target_cities_in_office": new_only_target,
        "include_hybrid": new_hybrid,
        "include_global_remote": new_global_remote,
    }


def cmd_save_profile(
    json_path: Path,
    db_path: Path,
    profile_path: Path,
    sync_keywords: bool = True,
) -> dict[str, Any]:
    """Aday profilini Pydantic ile doğrulayıp profile.json'a kaydeder ve arama terimlerini eşitler."""
    init_db(db_path)
    raw = json_path.read_text(encoding="utf-8-sig")
    parsed = CandidateProfile.model_validate_json(raw)
    saved = save_profile(parsed, profile_path=profile_path)
    synced_keywords: list[str] | None = None
    if sync_keywords:
        queries = saved.suggested_queries or saved.target_titles
        if queries:
            synced_keywords = queries[:6]
            with get_conn(db_path) as conn:
                conn.execute(
                    "UPDATE search_configs SET keywords_json = ?, updated_at = ? WHERE id = 1",
                    (json.dumps(synced_keywords, ensure_ascii=False), utc_now_iso()),
                )
    return {
        "saved_profile": saved.model_dump(),
        "profile_path": str(profile_path),
        "synced_keywords": synced_keywords,
    }


def cmd_stats(db_path: Path, profile_path: Path) -> dict[str, Any]:
    init_db(db_path)
    profile = load_profile(profile_path)
    cfg = cmd_config(db_path)
    with get_conn(db_path) as conn:
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN user_status != 'hidden' THEN 1 ELSE 0 END) AS all_fetched,
                SUM(CASE WHEN rule_passed = 1 AND user_status != 'hidden'
                         AND COALESCE(fit_score, 0) >= 60 THEN 1 ELSE 0 END) AS sana_uygun,
                SUM(CASE WHEN user_status != 'hidden' AND scoring_engine != 'antigravity' THEN 1 ELSE 0 END) AS pending_ag,
                SUM(CASE WHEN user_status != 'hidden'
                         AND (rule_passed = 0 OR (fit_score IS NOT NULL AND fit_score < 40)) THEN 1 ELSE 0 END) AS rejected
            FROM jobs
            """
        ).fetchone()
    return {
        "active_profile": profile.full_name if profile else None,
        "headline": profile.headline if profile else None,
        "office_cities": cfg["office_cities"],
        "sana_uygun": int(row["sana_uygun"] or 0),
        "pending_ag": int(row["pending_ag"] or 0),
        "rejected": int(row["rejected"] or 0),
        "all_fetched": int(row["all_fetched"] or 0),
    }


def cmd_export_pending(
    db_path: Path,
    profile_path: Path,
    out_path: Path,
    limit: int = 35,
    include_rejected: bool = False,
) -> dict[str, Any]:
    init_db(db_path)
    profile = load_profile(profile_path)
    cfg = cmd_config(db_path)
    where = "user_status != 'hidden' AND scoring_engine != 'antigravity'"
    if not include_rejected:
        where += " AND rule_passed = 1"

    with get_conn(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT id, source, title, company, location_raw, url, work_mode, scope_category,
                   rule_passed, rule_reason, fit_score, description, posted_at
            FROM jobs
            WHERE {where}
            ORDER BY rule_passed DESC, COALESCE(fit_score, 50) DESC, fetched_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    jobs_payload = [
        {
            "job_id": int(r["id"]),
            "source": str(r["source"]),
            "title": str(r["title"]),
            "company": str(r["company"]),
            "location_raw": str(r["location_raw"]),
            "url": str(r["url"]),
            "work_mode": str(r["work_mode"]),
            "scope_category": str(r["scope_category"]),
            "rule_passed": bool(r["rule_passed"]),
            "rule_reason": str(r["rule_reason"]),
            "prematch_score": r["fit_score"],
            "posted_at": str(r["posted_at"]),
            "description": str(r["description"])[:4500],
        }
        for r in rows
    ]

    out_path.parent.mkdir(parents=True, exist_ok=True)
    bundle = {
        "generated_at": utc_now_iso(),
        "search_config": {
            "office_cities": cfg["office_cities"],
            "only_target_cities_in_office": cfg["only_target_cities_in_office"],
            "include_hybrid": cfg["include_hybrid"],
            "include_global_remote": cfg["include_global_remote"],
        },
        "profile": profile.model_dump() if profile else None,
        "pending_count": len(jobs_payload),
        "jobs": jobs_payload,
    }
    out_path.write_text(json.dumps(bundle, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"exported_count": len(jobs_payload), "output_path": str(out_path)}


def cmd_scan_and_export(
    db_path: Path,
    profile_path: Path,
    out_path: Path,
    limit: int = 35,
    include_rejected: bool = False,
    local_days: int | None = None,
    tr_days: int | None = None,
    global_days: int | None = None,
    all_days: int | None = None,
    sources: list[str] | None = None,
    office_cities: list[str] | None = None,
) -> dict[str, Any]:
    init_db(db_path)
    if any(
        x is not None
        for x in (local_days, tr_days, global_days, all_days, sources, office_cities)
    ):
        cmd_config(
            db_path=db_path,
            local_days=local_days,
            tr_days=tr_days,
            global_days=global_days,
            all_days=all_days,
            sources=sources,
            office_cities=office_cities,
        )
    with get_conn(db_path) as conn:
        cur = conn.execute("INSERT INTO scan_runs (started_at, status) VALUES (?, 'running')", (utc_now_iso(),))
        scan_id = int(cur.lastrowid)

    scan_res = asyncio.run(execute_scan_run(scan_id=scan_id, db_path=db_path, profile_path=profile_path))
    export_res = cmd_export_pending(
        db_path=db_path,
        profile_path=profile_path,
        out_path=out_path,
        limit=limit,
        include_rejected=include_rejected,
    )
    return {"scan": scan_res, "export": export_res}


def cmd_apply_evaluations(
    json_path: Path,
    db_path: Path,
    profile_path: Path,
) -> dict[str, Any]:
    init_db(db_path)
    raw = json_path.read_text(encoding="utf-8-sig")
    batch = AntigravityEvaluationBatch.model_validate_json(raw)
    return apply_antigravity_evaluations(batch, db_path=db_path, profile_path=profile_path)


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="FilterMyJob Antigravity Veritabanı Köprüsü")
    parser.add_argument("--db", type=Path, default=settings.db_path)
    parser.add_argument("--profile", type=Path, default=settings.profile_path)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("stats", help="Veritabanı, hedef şehirler ve profil özetini gösterir")

    p_cfg = sub.add_parser("config", help="Hedef şehirleri, süreleri ve kaynakları görüntüler/günceller")
    p_cfg.add_argument("--cities", type=str, default=None, help="Virgülle ayrılmış hedef ofis şehirleri (boş: sadece Remote)")
    p_cfg.add_argument("--days", type=int, default=None, help="Tüm bölgeler için gün sayısı (1-30)")
    p_cfg.add_argument("--local-days", type=int, default=None, help="Hedef şehirler gün sayısı (1-30)")
    p_cfg.add_argument("--tr-days", type=int, default=None, help="Türkiye Remote/Hybrid gün sayısı (1-30)")
    p_cfg.add_argument("--global-days", type=int, default=None, help="Global Remote gün sayısı (1-30)")
    p_cfg.add_argument("--sources", type=str, default=None, help="Virgülle ayrılmış kaynaklar (ör. linkedin)")
    p_cfg.add_argument("--keywords", type=str, default=None, help="Virgülle ayrılmış arama kelimeleri")
    p_cfg.add_argument("--limit", type=int, default=None, help="Sorgu başına maksimum ilan limiti (5-100)")
    p_cfg.add_argument("--only-target-cities", type=str, default=None, help="true/false: Ofisten çalışma sadece hedef şehirler")
    p_cfg.add_argument("--include-hybrid", type=str, default=None, help="true/false: Hybrid ilanları dahil et")
    p_cfg.add_argument("--include-global-remote", type=str, default=None, help="true/false: Global Remote dahil et")

    p_prof = sub.add_parser("save-profile", help="Profil JSON dosyasını doğrulayıp data/profile.json olarak kaydeder")
    p_prof.add_argument("json_file", type=Path)
    p_prof.add_argument("--no-sync-keywords", action="store_true")

    p_exp = sub.add_parser("export-pending", help="Antigravity incelemesi bekleyen ilanları JSON olarak çıkarır")
    p_exp.add_argument("--out", type=Path, default=DATA_DIR / "pending_for_ag.json")
    p_exp.add_argument("--limit", type=int, default=35)
    p_exp.add_argument("--include-rejected", action="store_true")

    p_scan = sub.add_parser("scan-and-export", help="Yeni ilanları tarar ve bekleyenleri JSON olarak çıkarır")
    p_scan.add_argument("--out", type=Path, default=DATA_DIR / "pending_for_ag.json")
    p_scan.add_argument("--limit", type=int, default=35)
    p_scan.add_argument("--include-rejected", action="store_true")
    p_scan.add_argument("--cities", type=str, default=None)
    p_scan.add_argument("--days", type=int, default=None, help="Tüm bölgeler için gün ayarı")
    p_scan.add_argument("--local-days", type=int, default=None)
    p_scan.add_argument("--tr-days", type=int, default=None)
    p_scan.add_argument("--global-days", type=int, default=None)
    p_scan.add_argument("--sources", type=str, default=None)

    p_apply = sub.add_parser("apply-evaluations", help="Antigravity değerlendirme JSON'unu jobs.db içine işler")
    p_apply.add_argument("json_file", type=Path)

    args = parser.parse_args()
    if args.command == "stats":
        result = cmd_stats(args.db, args.profile)
    elif args.command == "config":
        result = cmd_config(
            args.db,
            local_days=args.local_days,
            tr_days=args.tr_days,
            global_days=args.global_days,
            all_days=args.days,
            sources=_split_csv_arg(args.sources),
            keywords=_split_csv_arg(args.keywords),
            office_cities=_split_csv_arg(args.cities),
            limit=args.limit,
            only_target_cities_in_office=_parse_bool_flag(args.only_target_cities),
            include_hybrid=_parse_bool_flag(args.include_hybrid),
            include_global_remote=_parse_bool_flag(args.include_global_remote),
        )
    elif args.command == "save-profile":
        result = cmd_save_profile(
            args.json_file,
            args.db,
            args.profile,
            sync_keywords=not args.no_sync_keywords,
        )
    elif args.command == "export-pending":
        result = cmd_export_pending(args.db, args.profile, args.out, args.limit, args.include_rejected)
    elif args.command == "scan-and-export":
        result = cmd_scan_and_export(
            args.db,
            args.profile,
            args.out,
            args.limit,
            args.include_rejected,
            local_days=args.local_days,
            tr_days=args.tr_days,
            global_days=args.global_days,
            all_days=args.days,
            sources=_split_csv_arg(args.sources),
            office_cities=_split_csv_arg(args.cities),
        )
    else:
        result = cmd_apply_evaluations(args.json_file, args.db, args.profile)

    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
