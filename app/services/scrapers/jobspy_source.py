"""Indeed ve isteğe bağlı ek ilan sayfalarını python-jobspy ile girişsiz tarar."""

from __future__ import annotations

import logging
import math
import time
from typing import Any

from jobspy import scrape_jobs

from app.models import RawJobListing
from app.services.scrapers import configured_proxies, redact_secrets_in_error

logger = logging.getLogger(__name__)


class _JobSpyLogCapture(logging.Handler):
    """JobSpy içinde fırlatılmadan loglanan 429/engel hatalarını yakalar."""

    def __init__(self) -> None:
        super().__init__(level=logging.ERROR)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


def _safe_str(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and math.isnan(value):
        return ""
    return str(value).strip()


def _safe_bool(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"true", "1", "yes"}:
        return True
    if text in {"false", "0", "no"}:
        return False
    return None


def _format_salary(row: dict[str, Any]) -> str:
    min_amt = row.get("min_amount")
    max_amt = row.get("max_amount")
    curr = _safe_str(row.get("currency"))
    interval = _safe_str(row.get("interval"))

    def valid_num(val: Any) -> bool:
        return val is not None and not (isinstance(val, float) and math.isnan(val))

    if not valid_num(min_amt) and not valid_num(max_amt):
        return ""
    low = f"{int(min_amt)}" if valid_num(min_amt) else ""
    high = f"{int(max_amt)}" if valid_num(max_amt) else ""
    span = f"{low} - {high}".strip(" -")
    return f"{span} {curr} ({interval})".strip()


def _df_to_listings(df: Any) -> list[RawJobListing]:
    if df is None or getattr(df, "empty", True):
        return []
    listings: list[RawJobListing] = []
    for record in df.to_dict(orient="records"):
        url = _safe_str(record.get("job_url"))
        direct_url = _safe_str(record.get("job_url_direct")) or url
        title = _safe_str(record.get("title"))
        company = _safe_str(record.get("company")) or "Bilinmeyen Şirket"
        if not title:
            continue
        listings.append(
            RawJobListing(
                external_id=_safe_str(record.get("id")) or url,
                source=_safe_str(record.get("site")) or "linkedin",
                title=title,
                company=company,
                location_raw=_safe_str(record.get("location")),
                url=url,
                apply_url=direct_url,
                description=_safe_str(record.get("description")),
                salary_raw=_format_salary(record),
                posted_at=_safe_str(record.get("date_posted")),
                source_is_remote=_safe_bool(record.get("is_remote")),
                source_work_type=_safe_str(record.get("work_from_home_type")),
            )
        )
    return listings


def fetch_jobspy_jobs(
    sites: list[str],
    keywords: list[str],
    office_cities: list[str] | None = None,
    hours_old: int = 720,
    results_wanted: int = 20,
    include_global_remote: bool = True,
    local_days: int = 30,
    tr_days: int = 30,
    global_days: int = 30,
) -> tuple[list[RawJobListing], dict[str, dict[str, Any]]]:
    """Belirtilen anahtar kelimeler için hedef şehirler, Türkiye ve Global Remote taraması yapar."""
    meta: dict[str, dict[str, Any]] = {
        site: {"fetched": 0, "passed": 0, "error": ""} for site in sites
    }
    collected: list[RawJobListing] = []
    seen_urls: set[str] = set()
    proxies = configured_proxies() or None

    active_keywords = keywords[:6]
    queries: list[dict[str, Any]] = []

    local_hours = max(24, min(720, local_days * 24))
    tr_hours = max(24, min(720, tr_days * 24))
    global_hours = max(24, min(720, global_days * 24))

    # 1. Hedef şehirler yerel taraması (Ofis + Hybrid yakalamak için)
    for raw_city in (office_cities or [])[:4]:
        city = " ".join(str(raw_city).split()).strip()
        if not city:
            continue
        loc_param = city if "," in city else f"{city}, Turkey"
        for kw in active_keywords[:3]:
            queries.append(
                {
                    "search_term": kw,
                    "location": loc_param,
                    "is_remote": False,
                    "country_indeed": "turkey",
                    "results_wanted": min(results_wanted, 15),
                    "hours_old": local_hours,
                    "fetch_description": True,
                }
            )

    # 2. Türkiye geneli taraması (TR Remote ve TR Hybrid için)
    for kw in active_keywords[:4]:
        queries.append(
            {
                "search_term": kw,
                "location": "Turkey",
                "is_remote": False,
                "country_indeed": "turkey",
                "results_wanted": min(results_wanted, 20),
                "hours_old": tr_hours,
                "fetch_description": True,
            }
        )

    # 3. Dünya geneli Remote taraması
    if include_global_remote:
        for kw in active_keywords[:3]:
            queries.append(
                {
                    "search_term": kw,
                    "location": "Worldwide" if "linkedin" in sites else "",
                    "is_remote": True,
                    "country_indeed": "usa",
                    "results_wanted": min(results_wanted, 15),
                    "hours_old": global_hours,
                    "fetch_description": True,
                }
            )

    jobspy_logger = logging.getLogger("jobspy")
    for site in sites:
        site_errors: list[str] = []
        for idx, q in enumerate(queries):
            query_loc = "United States" if (site == "indeed" and q["location"] == "Worldwide") else q["location"]
            capture = _JobSpyLogCapture()
            jobspy_logger.addHandler(capture)
            try:
                df = scrape_jobs(
                    site_name=[site],
                    search_term=q["search_term"],
                    location=query_loc,
                    is_remote=q["is_remote"],
                    results_wanted=q["results_wanted"],
                    hours_old=q.get("hours_old", hours_old),
                    country_indeed=q["country_indeed"],
                    proxies=proxies,
                    fetch_description=q["fetch_description"],
                    verbose=1,
                )
                rows = _df_to_listings(df)
                for row in rows:
                    key = row.url or f"{row.source}:{row.title}:{row.company}"
                    if key in seen_urls:
                        continue
                    seen_urls.add(key)
                    collected.append(row)
                    meta[site]["fetched"] += 1

                captured_text = " ".join(capture.messages).lower()
                if "429" in captured_text or "blocked" in captured_text or "rate" in captured_text:
                    site_errors.append(
                        f"{site.title()} geçici hız sınırı (429) uyguladı; birkaç dakika bekleyebilir veya .env'ye JOBSPY_PROXIES ekleyebilirsiniz"
                    )
                    break
            except Exception as exc:
                err_name = type(exc).__name__
                err_msg = redact_secrets_in_error(str(exc))
                logger.warning("JobSpy sorgu hatası (%s - %s): %s", site, q["search_term"], err_msg)
                if "429" in err_msg or "rate" in err_msg.lower():
                    site_errors.append(f"{site.title()} hız sınırı (429) uyguladı; biraz sonra tekrar deneyin")
                    break
                site_errors.append(f"{err_name}: {err_msg[:90]}")
            finally:
                jobspy_logger.removeHandler(capture)

            if idx < len(queries) - 1:
                time.sleep(0.8)

        if site_errors:
            meta[site]["error"] = site_errors[0]

    return collected, meta
