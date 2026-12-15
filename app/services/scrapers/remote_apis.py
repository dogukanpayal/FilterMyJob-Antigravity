"""Ücretsiz ve açık remote iş panoları JSON API bağlayıcıları (Himalayas, Remotive, Arbeitnow)."""

from __future__ import annotations

from datetime import datetime, timezone
import html
import logging
import re
from typing import Any

import httpx

from app.models import RawJobListing
from app.services.work_mode_filter import fold_text

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT = httpx.Timeout(15.0, connect=8.0)
USER_AGENT = "FilterMyJob/1.0 (Local Personal Job Search Assistant)"
_SCRIPT_STYLE_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")


def _format_pub_date(raw_val: Any) -> str:
    """Epoch saniye/milisaniye veya ISO tarihini YYYY-MM-DD biçimine çevirir."""
    if raw_val is None or raw_val == "":
        return ""
    text = str(raw_val).strip()
    if text.isdigit():
        ts = int(text)
        if ts > 10_000_000_000:
            ts = ts // 1000
        try:
            return datetime.fromtimestamp(ts, tz=timezone.utc).date().isoformat()
        except (OverflowError, OSError, ValueError):
            return text
    return text[:10] if len(text) >= 10 else text


def strip_html(raw: str) -> str:
    """HTML etiketlerini ve script/style bloklarını güvenli düz metne dönüştürür."""
    if not raw:
        return ""
    cleaned = _SCRIPT_STYLE_RE.sub(" ", raw)
    text = re.sub(r"</?(?:p|div|br|li|h[1-6]|tr)[^>]*>", "\n", cleaned, flags=re.IGNORECASE)
    text = _TAG_RE.sub(" ", text)
    text = html.unescape(text)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def _matches_any_keyword(job: RawJobListing, keywords: list[str]) -> bool:
    """Genel akıştan gelen ilanın kullanıcının arama terimlerinden biriyle eşleşip eşleşmediğine bakar."""
    if not keywords:
        return True
    haystack = fold_text(f"{job.title} {job.description[:1500]}")
    for kw in keywords:
        tokens = [t for t in re.split(r"[^a-z0-9]+", fold_text(kw)) if len(t) > 1]
        if not tokens:
            continue
        # En az ana terimin tüm kısa kelimeleri veya ana beceri geçsin
        if all(t in haystack for t in tokens):
            return True
    return False


async def fetch_himalayas_jobs(
    keywords: list[str],
    limit_per_query: int = 20,
    max_pages: int = 2,
    client: httpx.AsyncClient | None = None,
) -> list[RawJobListing]:
    """Himalayas açık remote API'sinden tüm hedef kelimeler ve offset sayfalamasıyla ilan çeker."""
    results: list[RawJobListing] = []
    seen_urls: set[str] = set()
    owns_client = client is None
    http_client = client or httpx.AsyncClient(timeout=DEFAULT_TIMEOUT, headers={"User-Agent": USER_AGENT})
    page_size = min(max(1, limit_per_query), 20)

    try:
        for kw in keywords[:6]:
            for page_idx in range(max(1, max_pages)):
                offset = page_idx * page_size
                resp = await http_client.get(
                    "https://himalayas.app/jobs/api/search",
                    params={"q": kw, "limit": page_size, "offset": offset},
                )
                resp.raise_for_status()
                payload: dict[str, Any] = resp.json()
                raw_jobs = payload.get("jobs", [])
                new_in_page = 0
                for item in raw_jobs:
                    url = str(item.get("applicationLink") or item.get("guid") or "")
                    if url and url in seen_urls:
                        continue
                    if url:
                        seen_urls.add(url)
                    new_in_page += 1

                    loc_list = item.get("locationRestrictions") or []
                    loc_str = ", ".join(str(x) for x in loc_list) if loc_list else "Worldwide (Remote)"
                    salary_min = item.get("minSalary")
                    salary_max = item.get("maxSalary")
                    currency = item.get("currency") or ""
                    salary_str = ""
                    if salary_min or salary_max:
                        salary_str = f"{salary_min or ''} - {salary_max or ''} {currency}".strip(" -")

                    results.append(
                        RawJobListing(
                            external_id=str(item.get("guid") or url),
                            source="himalayas",
                            title=str(item.get("title") or "Untitled Role").strip(),
                            company=str(item.get("companyName") or "Unknown Company").strip(),
                            location_raw=f"{loc_str} (Remote)" if "remote" not in loc_str.lower() else loc_str,
                            url=url,
                            apply_url=url,
                            description=strip_html(str(item.get("description") or item.get("excerpt") or "")),
                            salary_raw=salary_str,
                            posted_at=_format_pub_date(item.get("pubDate")),
                            source_is_remote=True,
                            source_work_type="remote",
                        )
                    )
                if len(raw_jobs) < page_size or new_in_page == 0:
                    break
    finally:
        if owns_client:
            await http_client.aclose()

    return results


async def fetch_remotive_jobs(
    keywords: list[str],
    limit: int = 80,
    client: httpx.AsyncClient | None = None,
) -> list[RawJobListing]:
    """Remotive açık API'sinden 2 istek/dk sınırına takılmadan tek toplu yazılım akışı çeker ve yerel süzer."""
    results: list[RawJobListing] = []
    seen_ids: set[str] = set()
    owns_client = client is None
    http_client = client or httpx.AsyncClient(timeout=DEFAULT_TIMEOUT, headers={"User-Agent": USER_AGENT})

    try:
        resp = await http_client.get(
            "https://remotive.com/api/remote-jobs",
            params={"category": "software-dev"},
        )
        resp.raise_for_status()
        payload: dict[str, Any] = resp.json()
        for item in payload.get("jobs", []):
            ext_id = str(item.get("id") or item.get("url") or "")
            if ext_id and ext_id in seen_ids:
                continue
            if ext_id:
                seen_ids.add(ext_id)

            loc = str(item.get("candidate_required_location") or "Worldwide").strip()
            listing = RawJobListing(
                external_id=ext_id,
                source="remotive",
                title=str(item.get("title") or "Untitled Role").strip(),
                company=str(item.get("company_name") or "Unknown Company").strip(),
                location_raw=f"{loc} (Remote)",
                url=str(item.get("url") or ""),
                apply_url=str(item.get("url") or ""),
                description=strip_html(str(item.get("description") or "")),
                salary_raw=str(item.get("salary") or ""),
                posted_at=_format_pub_date(item.get("publication_date")),
                source_is_remote=True,
                source_work_type="remote",
            )
            if _matches_any_keyword(listing, keywords):
                results.append(listing)
                if len(results) >= limit:
                    break
    finally:
        if owns_client:
            await http_client.aclose()

    return results


async def fetch_arbeitnow_jobs(
    keywords: list[str],
    limit: int = 80,
    max_pages: int = 5,
    client: httpx.AsyncClient | None = None,
) -> list[RawJobListing]:
    """Arbeitnow açık iş ilanı API'sinden Avrupa/Global remote ve hybrid ilanları çoklu sayfayla çeker."""
    results: list[RawJobListing] = []
    owns_client = client is None
    http_client = client or httpx.AsyncClient(timeout=DEFAULT_TIMEOUT, headers={"User-Agent": USER_AGENT})

    try:
        for page in range(1, max(1, max_pages) + 1):
            resp = await http_client.get(
                "https://www.arbeitnow.com/api/job-board-api",
                params={"page": page},
            )
            resp.raise_for_status()
            payload: dict[str, Any] = resp.json()
            items = payload.get("data", [])
            if not items:
                break

            for item in items:
                is_remote = bool(item.get("remote"))
                loc = str(item.get("location") or "").strip()
                if is_remote:
                    loc_display = f"{loc} (Remote)" if loc and "remote" not in loc.lower() else (loc or "Europe / Global (Remote)")
                else:
                    loc_display = loc
                listing = RawJobListing(
                    external_id=str(item.get("slug") or item.get("url") or ""),
                    source="arbeitnow",
                    title=str(item.get("title") or "Untitled Role").strip(),
                    company=str(item.get("company_name") or "Unknown Company").strip(),
                    location_raw=loc_display,
                    url=str(item.get("url") or ""),
                    apply_url=str(item.get("url") or ""),
                    description=strip_html(str(item.get("description") or "")),
                    posted_at=_format_pub_date(item.get("created_at")),
                    source_is_remote=is_remote,
                    source_work_type="remote" if is_remote else "",
                )
                if _matches_any_keyword(listing, keywords):
                    results.append(listing)
                    if len(results) >= limit:
                        return results
    finally:
        if owns_client:
            await http_client.aclose()

    return results
