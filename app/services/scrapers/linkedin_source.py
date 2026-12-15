"""Doğrudan LinkedIn açık SSR arama ve hafif ilan detayı bağlayıcısı (2 Aşamalı Sıfır Kayıp)."""

from __future__ import annotations

from dataclasses import dataclass
import html as html_lib
import logging
import random
import re
import time
from typing import Any, Callable
from urllib.parse import urlparse

from bs4 import BeautifulSoup
import requests

from app.models import RawJobListing, safe_http_url
from app.services.scrapers import configured_proxies, redact_secrets_in_error
from app.services.scrapers.remote_apis import strip_html

logger = logging.getLogger(__name__)

LINKEDIN_SEARCH_URL = "https://www.linkedin.com/jobs/search"
LINKEDIN_VIEW_URL = "https://www.linkedin.com/jobs/view/{job_id}"
TURKEY_GEO_ID = "102105699"
WORLDWIDE_GEO_ID = "92000000"

_DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
}

_JOB_ID_URL_RE = re.compile(r"/jobs/view/(?:[^/?]+-)?(\d+)")
_SIGNUP_PATH_PARTS = ("/signup", "/uas/login", "cold-join", "authwall")


@dataclass(frozen=True)
class LinkedInSearchQuery:
    label: str
    params: dict[str, str]
    assumed_work_type: str = ""
    assumed_is_remote: bool | None = None
    max_cards: int = 60


def extract_linkedin_job_id(card_urn: str = "", href: str = "") -> str:
    """Kart URN'si veya ilan bağlantısından sayısal LinkedIn ilan kimliğini çıkarır."""
    if card_urn:
        tail = card_urn.strip().split(":")[-1]
        if tail.isdigit():
            return tail
    if href:
        match = _JOB_ID_URL_RE.search(href)
        if match:
            return match.group(1)
    return ""


def build_keyword_groups(keywords: list[str], group_size: int = 2) -> list[str]:
    """Hedef rolleri LinkedIn OR arama sorgu gruplarına böler."""
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in keywords:
        val = " ".join(str(raw).split()).strip()
        if not val:
            continue
        key = val.lower()
        if key not in seen:
            seen.add(key)
            cleaned.append(val)

    if not cleaned:
        cleaned = ["Software Developer"]

    groups: list[str] = []
    for idx in range(0, len(cleaned), group_size):
        chunk = cleaned[idx : idx + group_size]
        if len(chunk) == 1:
            groups.append(chunk[0])
        else:
            groups.append(" OR ".join(chunk))
    return groups


def build_linkedin_search_plan(
    keywords: list[str],
    office_cities: list[str] | None = None,
    local_days: int = 30,
    tr_days: int = 30,
    global_days: int = 30,
    include_hybrid: bool = True,
    include_global_remote: bool = True,
    max_results_per_query: int = 25,
) -> list[LinkedInSearchQuery]:
    """Hedef şehirler, Türkiye Remote/Hybrid ve Global Remote için LinkedIn sorgu planı üretir."""
    all_or = " OR ".join(build_keyword_groups(keywords, group_size=6)[:1])
    paired_groups = build_keyword_groups(keywords, group_size=2)[:3]

    local_tpr = f"r{max(1, min(30, local_days)) * 86400}"
    tr_tpr = f"r{max(1, min(30, tr_days)) * 86400}"
    global_tpr = f"r{max(1, min(30, global_days)) * 86400}"
    card_cap = max(20, min(60, max_results_per_query * 2))

    queries: list[LinkedInSearchQuery] = []
    seen_cities: set[str] = set()
    for raw_city in (office_cities or [])[:5]:
        city = " ".join(str(raw_city).split()).strip()
        if not city or city.lower() in seen_cities:
            continue
        seen_cities.add(city.lower())
        loc_param = city if "," in city else f"{city}, Turkey"
        queries.append(
            LinkedInSearchQuery(
                label=f"{city} (Tümü)",
                params={"keywords": all_or, "location": loc_param, "f_TPR": local_tpr},
                max_cards=60,
            )
        )

    for grp in paired_groups:
        queries.append(
            LinkedInSearchQuery(
                label=f"TR Remote ({grp})",
                params={
                    "keywords": grp,
                    "geoId": TURKEY_GEO_ID,
                    "f_WT": "2",
                    "f_TPR": tr_tpr,
                    "sortBy": "DD",
                },
                assumed_work_type="remote",
                assumed_is_remote=True,
                max_cards=card_cap,
            )
        )

    if include_hybrid:
        for grp in paired_groups:
            queries.append(
                LinkedInSearchQuery(
                    label=f"TR Hybrid ({grp})",
                    params={
                        "keywords": grp,
                        "geoId": TURKEY_GEO_ID,
                        "f_WT": "3",
                        "f_TPR": tr_tpr,
                        "sortBy": "DD",
                    },
                    assumed_work_type="hybrid",
                    assumed_is_remote=False,
                    max_cards=card_cap,
                )
            )

    if include_global_remote:
        for grp in paired_groups:
            queries.append(
                LinkedInSearchQuery(
                    label=f"Global Remote ({grp})",
                    params={
                        "keywords": grp,
                        "geoId": WORLDWIDE_GEO_ID,
                        "f_WT": "2",
                        "f_TPR": global_tpr,
                        "sortBy": "DD",
                    },
                    assumed_work_type="remote",
                    assumed_is_remote=True,
                    max_cards=card_cap,
                )
            )

    return queries


def parse_linkedin_search_cards(
    html_text: str,
    assumed_work_type: str = "",
    assumed_is_remote: bool | None = None,
    limit: int = 60,
) -> list[RawJobListing]:
    """LinkedIn SSR arama sayfasındaki kartları temiz RawJobListing listesine çevirir."""
    if not html_text:
        return []

    soup = BeautifulSoup(html_text, "html.parser")
    cards = soup.select("div.base-search-card")
    results: list[RawJobListing] = []
    seen_ids: set[str] = set()

    for card in cards:
        link_el = card.select_one("a.base-card__full-link, a.base-search-card--link, a[href*='/jobs/view/']")
        href = str(link_el.get("href") or "") if link_el else ""
        job_id = extract_linkedin_job_id(str(card.get("data-entity-urn") or ""), href)
        if not job_id or job_id in seen_ids:
            continue

        title_el = card.select_one("h3.base-search-card__title")
        company_el = card.select_one("h4.base-search-card__subtitle")
        loc_el = card.select_one("span.job-search-card__location")
        time_el = card.select_one("time[datetime]")

        title = title_el.get_text(" ", strip=True) if title_el else ""
        if not title:
            continue
        company = company_el.get_text(" ", strip=True) if company_el else "Bilinmeyen Şirket"
        location_raw = loc_el.get_text(" ", strip=True) if loc_el else ""
        posted_at = str(time_el.get("datetime") or "").strip()[:10] if time_el else ""
        canonical_url = LINKEDIN_VIEW_URL.format(job_id=job_id)

        seen_ids.add(job_id)
        results.append(
            RawJobListing(
                external_id=job_id,
                source="linkedin",
                title=title,
                company=company,
                location_raw=location_raw,
                url=canonical_url,
                apply_url=canonical_url,
                description="",
                posted_at=posted_at,
                source_is_remote=assumed_is_remote,
                source_work_type=assumed_work_type,
            )
        )
        if len(results) >= limit:
            break

    return results


def _is_safe_external_apply(url: str) -> bool:
    clean = safe_http_url(url)
    if not clean:
        return False
    lower = clean.lower()
    if any(part in lower for part in _SIGNUP_PATH_PARTS):
        return False
    parsed = urlparse(clean)
    return bool(parsed.netloc)


def parse_linkedin_job_detail(html_text: str, job_id: str) -> dict[str, str]:
    """LinkedIn /jobs/view/{id} sayfasından açıklama, kıdem kriterleri ve varsa harici başvuru URL'si çıkarır."""
    canonical = LINKEDIN_VIEW_URL.format(job_id=job_id)
    if not html_text:
        return {"description": "", "apply_url": canonical}

    soup = BeautifulSoup(html_text, "html.parser")
    markup = soup.select_one(".show-more-less-html__markup")
    description = strip_html(str(markup)) if markup else ""

    criteria_parts: list[str] = []
    for item in soup.select("li.description__job-criteria-item"):
        header_el = item.select_one(".description__job-criteria-subheader")
        val_el = item.select_one(".description__job-criteria-text")
        key = header_el.get_text(" ", strip=True) if header_el else ""
        val = val_el.get_text(" ", strip=True) if val_el else ""
        if key and val:
            criteria_parts.append(f"{key}: {val}")

    if criteria_parts and description:
        description = f"[LinkedIn Kriterleri: {' · '.join(criteria_parts)}]\n\n{description}"
    elif criteria_parts:
        description = f"[LinkedIn Kriterleri: {' · '.join(criteria_parts)}]"

    apply_url = canonical
    code_el = soup.select_one("code#applyUrl")
    if code_el:
        raw_code = html_lib.unescape(code_el.get_text(strip=True)).strip().strip('"').strip("'")
        if _is_safe_external_apply(raw_code):
            apply_url = raw_code

    return {"description": description[:25_000], "apply_url": apply_url}


def _get_with_backoff(
    session: requests.Session,
    url: str,
    params: dict[str, Any] | None = None,
    proxies_list: list[str] | None = None,
    proxy_idx: int = 0,
    sleep_fn: Callable[[float], None] = time.sleep,
    timeout: float = 12.0,
) -> tuple[requests.Response | None, str]:
    """HTTP 429 hız sınırında tek adımlı kontrollü geri çekilme (4s) ile GET isteği atar."""
    backoff_delays = (4.0,)
    last_error = ""
    proxy_pool = proxies_list or []

    for attempt in range(len(backoff_delays) + 1):
        req_proxies = None
        if proxy_pool:
            chosen = proxy_pool[(proxy_idx + attempt) % len(proxy_pool)]
            req_proxies = {"http": chosen, "https": chosen}
        try:
            resp = session.get(url, params=params, proxies=req_proxies, timeout=timeout)
        except Exception as exc:
            last_error = redact_secrets_in_error(f"{type(exc).__name__}: {exc}")
            logger.warning("LinkedIn ağ hatası (%s): %s", url, last_error)
            if attempt < len(backoff_delays):
                sleep_fn(backoff_delays[attempt])
                continue
            return None, last_error

        if resp.status_code == 200:
            if any(part in str(getattr(resp, "url", "")).lower() for part in _SIGNUP_PATH_PARTS):
                return None, "LinkedIn giriş duvarına yönlendirdi."
            return resp, ""

        if resp.status_code == 429:
            last_error = "LinkedIn geçici hız sınırı (429) uyguladı"
            if attempt < len(backoff_delays):
                wait_sec = backoff_delays[attempt]
                logger.info("LinkedIn 429 algılandı, %.1f sn bekleniyor...", wait_sec)
                sleep_fn(wait_sec)
                continue
            return None, last_error

        last_error = f"HTTP {resp.status_code}"
        return None, last_error

    return None, last_error


def fetch_linkedin_search_cards(
    keywords: list[str],
    office_cities: list[str] | None = None,
    local_days: int = 30,
    tr_days: int = 30,
    global_days: int = 30,
    include_hybrid: bool = True,
    include_global_remote: bool = True,
    max_results_per_query: int = 25,
    session: requests.Session | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    max_search_seconds: float = 55.0,
) -> tuple[list[RawJobListing], dict[str, Any]]:
    """1. Aşama: LinkedIn SSR arama sayfalarından tüm ilan kartlarını sıfır kayıpla toplar."""
    owns_session = session is None
    sess = session or requests.Session()
    if owns_session:
        sess.headers.update(_DEFAULT_HEADERS)

    proxies_list = configured_proxies()
    plan = build_linkedin_search_plan(
        keywords=keywords,
        office_cities=office_cities,
        local_days=local_days,
        tr_days=tr_days,
        global_days=global_days,
        include_hybrid=include_hybrid,
        include_global_remote=include_global_remote,
        max_results_per_query=max_results_per_query,
    )

    all_cards: list[RawJobListing] = []
    seen_ids: set[str] = set()
    rate_limit_hits = 0
    errors: list[str] = []
    started = time.monotonic()

    try:
        for idx, query in enumerate(plan):
            if idx > 0 and (time.monotonic() - started) >= max_search_seconds:
                errors.append("LinkedIn arama zaman bütçesi dolduğu için kalan sorgular sonraki tura bırakıldı")
                break
            resp, err = _get_with_backoff(
                session=sess,
                url=LINKEDIN_SEARCH_URL,
                params=query.params,
                proxies_list=proxies_list,
                proxy_idx=idx,
                sleep_fn=sleep_fn,
            )
            if resp is None:
                if "429" in err:
                    rate_limit_hits += 1
                    errors.append(f"{query.label}: {err}")
                    if rate_limit_hits >= 3:
                        break
                else:
                    errors.append(f"{query.label}: {err}")
            else:
                rate_limit_hits = 0
                cards = parse_linkedin_search_cards(
                    resp.text,
                    assumed_work_type=query.assumed_work_type,
                    assumed_is_remote=query.assumed_is_remote,
                    limit=query.max_cards,
                )
                for item in cards:
                    if item.external_id in seen_ids:
                        continue
                    seen_ids.add(item.external_id)
                    all_cards.append(item)

            if idx < len(plan) - 1 and (time.monotonic() - started) < max_search_seconds:
                sleep_fn(random.uniform(1.0, 1.8))
    finally:
        if owns_session:
            sess.close()

    meta_error = ""
    if errors and not all_cards:
        if any("429" in err for err in errors):
            meta_error = (
                "LinkedIn geçici hız sınırı (429) uyguladı; birkaç dakika bekleyebilir "
                "veya .env dosyasına JOBSPY_PROXIES ekleyebilirsiniz."
            )
        else:
            meta_error = f"LinkedIn arama hatası: {errors[0]}"
    elif errors:
        meta_error = f"Kısmi LinkedIn uyarısı: {errors[0]}"

    return all_cards, {"fetched": len(all_cards), "passed": 0, "error": meta_error}


def enrich_linkedin_job_descriptions(
    job_ids: list[str],
    max_details: int = 12,
    session: requests.Session | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    max_detail_seconds: float = 40.0,
) -> tuple[dict[str, dict[str, str]], str]:
    """2. Aşama: Yalnızca açıklaması eksik yeni LinkedIn ilanlarının tam metnini hafif uçtan çeker."""
    unique_ids: list[str] = []
    seen: set[str] = set()
    for jid in job_ids:
        clean_id = str(jid or "").strip()
        if clean_id.isdigit() and clean_id not in seen:
            seen.add(clean_id)
            unique_ids.append(clean_id)

    targets = unique_ids[: max(0, max_details)]
    if not targets:
        return {}, ""

    owns_session = session is None
    sess = session or requests.Session()
    if owns_session:
        sess.headers.update(_DEFAULT_HEADERS)

    proxies_list = configured_proxies()
    enriched: dict[str, dict[str, str]] = {}
    consecutive_429 = 0
    warning_msg = ""
    started = time.monotonic()

    try:
        for idx, jid in enumerate(targets):
            if idx > 0 and (time.monotonic() - started) >= max_detail_seconds:
                warning_msg = (
                    "LinkedIn detay zaman bütçesi dolduğu için kalan açıklamalar "
                    "sonraki taramaya bırakıldı (ilan kartları korundu)."
                )
                break
            url = LINKEDIN_VIEW_URL.format(job_id=jid)
            resp, err = _get_with_backoff(
                session=sess,
                url=url,
                proxies_list=proxies_list,
                proxy_idx=idx,
                sleep_fn=sleep_fn,
            )
            if resp is None:
                if "429" in err:
                    consecutive_429 += 1
                    if consecutive_429 >= 2:
                        warning_msg = (
                            "LinkedIn detay hız sınırı nedeniyle kalan açıklamalar "
                            "sonraki taramaya bırakıldı (ilan kartları korundu)."
                        )
                        break
                continue

            consecutive_429 = 0
            detail = parse_linkedin_job_detail(resp.text, jid)
            if detail["description"] or detail["apply_url"]:
                enriched[jid] = detail

            if idx < len(targets) - 1 and (time.monotonic() - started) < max_detail_seconds:
                sleep_fn(random.uniform(0.9, 1.5))
    finally:
        if owns_session:
            sess.close()

    return enriched, warning_msg
