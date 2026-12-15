"""SQLite veritabanı katmanı, şema kurulumu ve geriye uyumlu geçişler."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from app.config import settings


def utc_now_iso() -> str:
    """UTC ISO-8601 zaman damgası üretir."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def ensure_parent_dir(db_path: Path) -> None:
    """Veritabanı klasörünün var olmasını sağlar."""
    db_path.parent.mkdir(parents=True, exist_ok=True)


@contextmanager
def get_conn(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    """Atomik transaction ve WAL destekli SQLite bağlantısı sağlar."""
    target = db_path or settings.db_path
    ensure_parent_dir(target)
    conn = sqlite3.connect(str(target), timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS search_configs (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    keywords_json TEXT NOT NULL,
    sources_json TEXT NOT NULL,
    office_cities_json TEXT NOT NULL DEFAULT '[]',
    hours_old INTEGER NOT NULL DEFAULT 720,
    local_days INTEGER NOT NULL DEFAULT 30,
    tr_days INTEGER NOT NULL DEFAULT 30,
    global_days INTEGER NOT NULL DEFAULT 30,
    max_results_per_query INTEGER NOT NULL DEFAULT 25,
    include_global_remote INTEGER NOT NULL DEFAULT 1,
    include_hybrid INTEGER NOT NULL DEFAULT 1,
    only_target_cities_in_office INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    dedup_key TEXT NOT NULL UNIQUE,
    external_id TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL,
    title TEXT NOT NULL,
    company TEXT NOT NULL,
    location_raw TEXT NOT NULL DEFAULT '',
    country TEXT NOT NULL DEFAULT '',
    city TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    apply_url TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    salary_raw TEXT NOT NULL DEFAULT '',
    posted_at TEXT NOT NULL DEFAULT '',
    fetched_at TEXT NOT NULL,
    work_mode TEXT NOT NULL DEFAULT 'unknown',
    scope_category TEXT NOT NULL DEFAULT 'needs_review',
    rule_passed INTEGER NOT NULL DEFAULT 0,
    rule_reason TEXT NOT NULL DEFAULT '',
    visa_or_relocation_flag INTEGER NOT NULL DEFAULT 0,
    visa_note TEXT NOT NULL DEFAULT '',
    fit_score INTEGER,
    hire_probability_label TEXT NOT NULL DEFAULT '',
    fit_summary TEXT NOT NULL DEFAULT '',
    matched_skills_json TEXT NOT NULL DEFAULT '[]',
    missing_skills_json TEXT NOT NULL DEFAULT '[]',
    risk_note TEXT NOT NULL DEFAULT '',
    scoring_engine TEXT NOT NULL DEFAULT '',
    scored_profile_hash TEXT NOT NULL DEFAULT '',
    user_status TEXT NOT NULL DEFAULT 'new',
    user_notes TEXT NOT NULL DEFAULT '',
    scored_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scan_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'running',
    sources_summary_json TEXT NOT NULL DEFAULT '{}',
    fetched_count INTEGER NOT NULL DEFAULT 0,
    rule_passed_count INTEGER NOT NULL DEFAULT 0,
    scored_count INTEGER NOT NULL DEFAULT 0,
    error_message TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_jobs_rule_passed_score
    ON jobs (rule_passed, fit_score DESC, fetched_at DESC);
CREATE INDEX IF NOT EXISTS idx_jobs_scope_status
    ON jobs (scope_category, user_status);
CREATE INDEX IF NOT EXISTS idx_jobs_source
    ON jobs (source);
CREATE INDEX IF NOT EXISTS idx_jobs_engine
    ON jobs (scoring_engine);
"""


DEFAULT_KEYWORDS = [
    "Software Developer",
    "Backend Developer",
    "Frontend Developer",
    "Full Stack Developer",
    "Mobile Developer",
]
DEFAULT_SOURCES = ["linkedin"]
DEFAULT_OFFICE_CITIES: list[str] = []


def _migrate_jobs_columns(conn: sqlite3.Connection) -> None:
    """Mevcut veritabanlarında eksik yeni sütun varsa güvenle ekler."""
    cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(jobs)").fetchall()}
    if "scored_profile_hash" not in cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN scored_profile_hash TEXT NOT NULL DEFAULT ''")


def _migrate_search_configs_columns(conn: sqlite3.Connection) -> None:
    """Mevcut search_configs tablosuna dinamik şehir ve bölge gün sütunlarını ekler."""
    cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(search_configs)").fetchall()}
    if "office_cities_json" not in cols:
        conn.execute("ALTER TABLE search_configs ADD COLUMN office_cities_json TEXT NOT NULL DEFAULT '[]'")
    for col in ("local_days", "tr_days", "global_days"):
        if col not in cols:
            conn.execute(f"ALTER TABLE search_configs ADD COLUMN {col} INTEGER NOT NULL DEFAULT 30")
    if "only_target_cities_in_office" not in cols:
        conn.execute(
            "ALTER TABLE search_configs ADD COLUMN only_target_cities_in_office INTEGER NOT NULL DEFAULT 1"
        )


def init_db(db_path: Path | None = None) -> None:
    """Tabloları ve varsayılan arama ayarını idempotent biçimde oluşturur."""
    with get_conn(db_path) as conn:
        conn.executescript(SCHEMA_SQL)
        _migrate_jobs_columns(conn)
        _migrate_search_configs_columns(conn)
        existing = conn.execute("SELECT id FROM search_configs WHERE id = 1").fetchone()
        if not existing:
            conn.execute(
                """
                INSERT INTO search_configs (
                    id, keywords_json, sources_json, office_cities_json, hours_old,
                    local_days, tr_days, global_days, max_results_per_query,
                    include_global_remote, include_hybrid, only_target_cities_in_office, updated_at
                ) VALUES (1, ?, ?, ?, 720, 30, 30, 30, 25, 1, 1, 1, ?)
                """,
                (
                    json.dumps(DEFAULT_KEYWORDS, ensure_ascii=False),
                    json.dumps(DEFAULT_SOURCES, ensure_ascii=False),
                    json.dumps(DEFAULT_OFFICE_CITIES, ensure_ascii=False),
                    utc_now_iso(),
                ),
            )
        conn.execute(
            """
            UPDATE scan_runs
            SET status = 'failed',
                finished_at = ?,
                error_message = CASE
                    WHEN error_message = '' THEN 'Sunucu yeniden başlatıldığı için tarama sonlandırıldı.'
                    ELSE error_message
                END
            WHERE status = 'running'
            """,
            (utc_now_iso(),),
        )
