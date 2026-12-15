"""Açık JSON Remote API bağlayıcıları (Himalayas, Remotive, Arbeitnow) ve HTML temizleme testleri."""

import asyncio
import logging
from unittest.mock import patch

import httpx
import pandas as pd

from app.models import RawJobListing
from app.services.scrapers.jobspy_source import fetch_jobspy_jobs, redact_secrets_in_error
from app.services.scrapers.remote_apis import (
    _format_pub_date,
    fetch_arbeitnow_jobs,
    fetch_himalayas_jobs,
    fetch_remotive_jobs,
    strip_html,
)


def test_strip_html_removes_scripts_and_tags():
    raw = "<p>Merhaba <strong>Python</strong></p><script>alert(1)</script><ul><li>FastAPI</li></ul>"
    cleaned = strip_html(raw)
    assert "<p>" not in cleaned
    assert "<script>" not in cleaned
    assert "alert(1)" not in cleaned
    assert "Python" in cleaned
    assert "FastAPI" in cleaned


def test_remote_api_connectors_parse_payloads():
    himalayas_offsets: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "himalayas.app" in url:
            off = request.url.params.get("offset", "0")
            himalayas_offsets.append(off)
            if off == "0":
                return httpx.Response(
                    200,
                    json={
                        "jobs": [
                            {
                                "guid": "h1",
                                "title": "Senior Python Engineer",
                                "companyName": "CloudBase",
                                "locationRestrictions": ["Worldwide"],
                                "minSalary": 80000,
                                "maxSalary": 110000,
                                "currency": "USD",
                                "applicationLink": "https://himalayas.app/jobs/1",
                                "description": "<p>FastAPI and Docker required</p>",
                                "pubDate": "2026-12-01",
                            }
                        ]
                    },
                )
            return httpx.Response(200, json={"jobs": []})
        if "remotive.com" in url:
            assert request.url.params.get("category") == "software-dev"
            return httpx.Response(
                200,
                json={
                    "jobs": [
                        {
                            "id": 99,
                            "title": "Backend Developer",
                            "company_name": "RemCo",
                            "candidate_required_location": "EMEA",
                            "url": "https://remotive.com/jobs/99",
                            "description": "<div>Python SQL</div>",
                            "salary": "$70k",
                            "publication_date": "2026-12-02",
                        },
                        {
                            "id": 100,
                            "title": "Pastry Chef",
                            "company_name": "Bakery",
                            "candidate_required_location": "Worldwide",
                            "url": "https://remotive.com/jobs/100",
                            "description": "<div>Cake baking</div>",
                        },
                    ]
                },
            )
        if "arbeitnow.com" in url:
            page = request.url.params.get("page", "1")
            if page == "1":
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "slug": "py-1",
                                "title": "Python Developer",
                                "company_name": "EuroTech",
                                "location": "Berlin",
                                "remote": True,
                                "url": "https://arbeitnow.com/jobs/py-1",
                                "description": "<p>Python FastAPI</p>",
                                "created_at": "1733400000",
                            },
                            {
                                "slug": "chef-1",
                                "title": "Pastry Chef",
                                "company_name": "Bakery",
                                "location": "Munich",
                                "remote": False,
                                "url": "https://arbeitnow.com/jobs/chef-1",
                                "description": "<p>Baking cakes</p>",
                            },
                        ]
                    },
                )
            if page == "3":
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "slug": "py-3",
                                "title": "Python Backend Developer",
                                "company_name": "NordTech",
                                "location": "Hamburg",
                                "remote": True,
                                "url": "https://arbeitnow.com/jobs/py-3",
                                "description": "<p>Python API</p>",
                                "created_at": "1733400000",
                            }
                        ]
                    },
                )
            return httpx.Response(200, json={"data": [] if int(page) > 3 else [{"slug": "x", "title": "Other", "company_name": "C", "url": "https://arbeitnow.com/x", "description": "none"}]})
        return httpx.Response(404)

    async def run_all():
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            h_jobs = await fetch_himalayas_jobs(["Python", "Backend", "Mobile", "Android", "Full Stack", "Frontend"], client=client)
            r_jobs = await fetch_remotive_jobs(["Backend"], client=client)
            a_jobs = await fetch_arbeitnow_jobs(["Python"], client=client)
            return h_jobs, r_jobs, a_jobs

    h_jobs, r_jobs, a_jobs = asyncio.run(run_all())
    assert len(h_jobs) == 1
    assert len(himalayas_offsets) == 6  # İlk 6 kelimenin tamamı taranmalı
    assert h_jobs[0].salary_raw == "80000 - 110000 USD"
    assert len(r_jobs) == 1  # Remotive yerel süzgeci Pastry Chef'i elemeli
    assert r_jobs[0].source == "remotive"
    assert len(a_jobs) == 2  # Sayfa 1 ve Sayfa 3'ten Python ilanları gelmeli, Pastry Chef elenmeli
    assert a_jobs[0].title == "Python Developer"
    assert _format_pub_date("1733400000") == "2024-12-05"


def test_jobspy_429_log_capture_sets_friendly_error():
    def fake_scrape_jobs(**kwargs):
        logging.getLogger("jobspy.linkedin").error("response status code 429 (blocked: use a proxy)")
        return pd.DataFrame()

    with patch("app.services.scrapers.jobspy_source.scrape_jobs", side_effect=fake_scrape_jobs):
        listings, meta = fetch_jobspy_jobs(
            sites=["linkedin"],
            keywords=["Python Developer"],
            include_global_remote=False,
        )
    assert listings == []
    assert "429" in meta["linkedin"]["error"]


def test_external_url_xss_sanitization_and_proxy_redaction():
    bad = RawJobListing(
        source="himalayas",
        title="Backend Dev",
        company="Co",
        url="javascript:alert(1)",
        apply_url="data:text/html,<script>alert(1)</script>",
    )
    assert bad.url == ""
    assert bad.apply_url == ""

    good = RawJobListing(
        source="himalayas",
        title="Backend Dev",
        company="Co",
        url="https://example.com/job/1",
    )
    assert good.url == "https://example.com/job/1"

    err = "ProxyError: Failed connecting via http://testuser:mySecretPass@192.168.1.50:8080"
    redacted = redact_secrets_in_error(err)
    assert "mySecretPass" not in redacted
    assert "http://***@192.168.1.50:8080" in redacted
