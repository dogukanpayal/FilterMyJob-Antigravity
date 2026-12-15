"""Doğrudan 2 aşamalı LinkedIn SSR arama, dinamik şehir planı ve 429 kurtarma testleri."""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.db import get_conn, utc_now_iso
from app.main import create_app
from app.models import RawJobListing
from app.services.pipeline import execute_scan_run
from app.services.scrapers.linkedin_source import (
    build_keyword_groups,
    build_linkedin_search_plan,
    enrich_linkedin_job_descriptions,
    fetch_linkedin_search_cards,
    parse_linkedin_job_detail,
    parse_linkedin_search_cards,
)


def _sample_search_html() -> str:
    return """
    <html><body>
      <div class="base-search-card" data-entity-urn="urn:li:jobPosting:123456789">
        <a class="base-card__full-link" href="https://tr.linkedin.com/jobs/view/junior-python-developer-123456789?trk=public"></a>
        <h3 class="base-search-card__title">Junior Python Developer</h3>
        <h4 class="base-search-card__subtitle"><a href="https://linkedin.com/company/anadolu">Anadolu Tech</a></h4>
        <span class="job-search-card__location">İzmir, Türkiye</span>
        <time datetime="2026-12-05">1 gün önce</time>
      </div>
      <div class="base-search-card" data-entity-urn="urn:li:jobPosting:123456789">
        <h3 class="base-search-card__title">Duplicate Card</h3>
      </div>
      <div class="base-search-card" data-entity-urn="urn:li:jobPosting:987654321">
        <a class="base-card__full-link" href="https://www.linkedin.com/jobs/view/backend-developer-987654321"></a>
        <h3 class="base-search-card__title">Backend Developer</h3>
        <h4 class="base-search-card__subtitle">Ege Yazılım</h4>
        <span class="job-search-card__location">Ankara, Türkiye</span>
        <time datetime="2026-12-04">2 gün önce</time>
      </div>
    </body></html>
    """


def test_build_keyword_groups_and_dynamic_city_search_plan():
    kws = [
        "Mobile Developer",
        "Android Developer",
        "Full Stack Developer",
        "Software Developer",
        "Backend Developer",
        "Frontend Developer",
    ]
    groups = build_keyword_groups(kws, group_size=2)
    assert len(groups) == 3
    assert "Backend Developer OR Frontend Developer" in groups[2]

    plan = build_linkedin_search_plan(
        keywords=kws,
        office_cities=["İzmir", "Berlin, Germany"],
        local_days=30,
        tr_days=14,
        global_days=7,
        include_hybrid=True,
        include_global_remote=True,
    )
    izmir_q = [q for q in plan if "İzmir" in q.label][0]
    berlin_q = [q for q in plan if "Berlin" in q.label][0]
    tr_remote_q = [q for q in plan if q.label.startswith("TR Remote")]
    tr_hybrid_q = [q for q in plan if q.label.startswith("TR Hybrid")]
    global_q = [q for q in plan if q.label.startswith("Global Remote")]

    assert izmir_q.params["location"] == "İzmir, Turkey"
    assert izmir_q.params["f_TPR"] == "r2592000"
    assert berlin_q.params["location"] == "Berlin, Germany"
    assert "Backend Developer" in izmir_q.params["keywords"]
    assert len(tr_remote_q) == 3
    assert tr_remote_q[0].params["f_TPR"] == "r1209600"
    assert tr_remote_q[0].params["f_WT"] == "2"
    assert tr_remote_q[0].params["geoId"] == "102105699"
    assert len(tr_hybrid_q) == 3
    assert tr_hybrid_q[0].params["f_WT"] == "3"
    assert len(global_q) == 3
    assert global_q[0].params["f_TPR"] == "r604800"
    assert global_q[0].params["geoId"] == "92000000"

    remote_only_plan = build_linkedin_search_plan(keywords=kws, office_cities=[])
    assert all("(Tümü)" not in q.label for q in remote_only_plan)


def test_parse_linkedin_search_cards_and_detail_criteria():
    cards = parse_linkedin_search_cards(_sample_search_html())
    assert len(cards) == 2
    assert cards[0].external_id == "123456789"
    assert cards[0].url == "https://www.linkedin.com/jobs/view/123456789"
    assert cards[0].location_raw == "İzmir, Türkiye"
    assert cards[1].external_id == "987654321"

    detail_html = """
    <html><body>
      <div class="show-more-less-html__markup">
        <p>Python ve <strong>FastAPI</strong> bilen geliştirici.</p>
      </div>
      <ul class="description__job-criteria-list">
        <li class="description__job-criteria-item">
          <h3 class="description__job-criteria-subheader">Kıdem düzeyi</h3>
          <span class="description__job-criteria-text">Başlangıç seviyesi</span>
        </li>
      </ul>
      <code id="applyUrl">"https://careers.example.com/apply/123"</code>
    </body></html>
    """
    parsed = parse_linkedin_job_detail(detail_html, "123456789")
    assert "Kıdem düzeyi: Başlangıç seviyesi" in parsed["description"]
    assert "FastAPI" in parsed["description"]
    assert parsed["apply_url"] == "https://careers.example.com/apply/123"

    cold_join_html = """
    <div class="show-more-less-html__markup"><p>İçerik</p></div>
    <code id="applyUrl">"https://www.linkedin.com/signup/cold-join?session_redirect=abc"</code>
    """
    parsed_cold = parse_linkedin_job_detail(cold_join_html, "555")
    assert parsed_cold["apply_url"] == "https://www.linkedin.com/jobs/view/555"


def test_linkedin_429_backoff_and_stage2_graceful_partial():
    sleeps: list[float] = []
    calls: list[str] = []

    class FakeSession:
        def get(self, url, params=None, proxies=None, timeout=15):
            calls.append(url)
            if len(calls) == 1:
                return SimpleNamespace(status_code=429, text="", url=url)
            return SimpleNamespace(status_code=200, text=_sample_search_html(), url=url)

    cards, meta = fetch_linkedin_search_cards(
        keywords=["Python Developer"],
        office_cities=["İzmir"],
        include_hybrid=False,
        include_global_remote=False,
        session=FakeSession(),
        sleep_fn=sleeps.append,
    )
    assert len(cards) == 2
    assert meta["error"] == ""
    assert 4.0 in sleeps

    class Detail429Session:
        def get(self, url, params=None, proxies=None, timeout=15):
            if "123456789" in url:
                return SimpleNamespace(
                    status_code=200,
                    text='<div class="show-more-less-html__markup"><p>İzmir Python</p></div>',
                    url=url,
                )
            return SimpleNamespace(status_code=429, text="", url=url)

    enriched, warn = enrich_linkedin_job_descriptions(
        ["123456789", "987654321", "111222333"],
        session=Detail429Session(),
        sleep_fn=lambda _s: None,
    )
    assert "123456789" in enriched
    assert "987654321" not in enriched
    assert "sonraki taramaya" in warn


def test_pipeline_two_stage_linkedin_enrichment_preserves_cards(tmp_path: Path):
    db_file = tmp_path / "li_pipe.db"
    prof_file = tmp_path / "profile.json"

    with TestClient(create_app(db_path=db_file, profile_path=prof_file)) as client:
        client.put(
            "/api/profile",
            json={
                "full_name": "Örnek Aday",
                "headline": "Junior Python Developer",
                "experience_years": 1.0,
                "seniority_level": "Junior",
                "target_titles": ["Python Developer"],
                "primary_skills": ["Python", "FastAPI"],
                "exclude_signals": ["Senior", "5+ years"],
            },
        )
        client.put(
            "/api/settings",
            json={
                "keywords": ["Python Developer"],
                "sources": ["linkedin"],
                "office_cities": ["İzmir"],
                "local_days": 30,
                "tr_days": 30,
                "global_days": 7,
            },
        )

        stage1_cards = [
            RawJobListing(
                external_id="1001",
                source="linkedin",
                title="Python Developer",
                company="Ege Tech",
                location_raw="İzmir, Türkiye",
                url="https://www.linkedin.com/jobs/view/1001",
                apply_url="https://www.linkedin.com/jobs/view/1001",
                description="",
                posted_at="2026-12-05",
            ),
            RawJobListing(
                external_id="1002",
                source="linkedin",
                title="Backend Developer",
                company="Remote TR Co",
                location_raw="Türkiye",
                url="https://www.linkedin.com/jobs/view/1002",
                apply_url="https://www.linkedin.com/jobs/view/1002",
                description="",
                source_is_remote=True,
                source_work_type="remote",
                posted_at="2026-12-05",
            ),
        ]

        detail_map = {
            "1001": {
                "description": "İzmir ofisimizde Python ve FastAPI ile backend geliştirme.",
                "apply_url": "https://www.linkedin.com/jobs/view/1001",
            }
        }

        with (
            patch(
                "app.services.pipeline.fetch_linkedin_search_cards",
                return_value=(stage1_cards, {"fetched": 2, "passed": 0, "error": ""}),
            ),
            patch(
                "app.services.pipeline.enrich_linkedin_job_descriptions",
                return_value=(detail_map, "LinkedIn detay hız sınırı uyarısı."),
            ),
        ):
            with get_conn(db_file) as conn:
                cur = conn.execute("INSERT INTO scan_runs (started_at, status) VALUES (?, 'running')", (utc_now_iso(),))
                scan_id = int(cur.lastrowid)

            res = asyncio.run(execute_scan_run(scan_id=scan_id, db_path=db_file, profile_path=prof_file))

        assert res["fetched_count"] == 2
        assert res["status"] == "partial"
        jobs = client.get("/api/jobs?scope=all_fetched").json()["items"]
        assert len(jobs) == 2
        by_ext = {j["title"]: j for j in jobs}
        assert "FastAPI" in by_ext["Python Developer"]["description"]
        assert by_ext["Backend Developer"]["description"] == ""
        assert "tamamlanır" in by_ext["Backend Developer"]["fit_summary"]


def test_linkedin_wall_clock_budget_cuts_cleanly():
    calls: list[str] = []

    class MultiCardSession:
        def get(self, url, params=None, proxies=None, timeout=12.0):
            calls.append(str(params.get("f_WT") if params else url))
            if "view" in url:
                return SimpleNamespace(
                    status_code=200,
                    text='<div class="show-more-less-html__markup"><p>Python</p></div>',
                    url=url,
                )
            return SimpleNamespace(status_code=200, text=_sample_search_html(), url=url)

    cards, meta = fetch_linkedin_search_cards(
        keywords=["Mobile Developer", "Backend Developer", "Frontend Developer"],
        office_cities=["İzmir"],
        max_search_seconds=0.0,
        session=MultiCardSession(),
        sleep_fn=lambda _s: None,
    )
    assert len(cards) == 2
    assert "zaman bütçesi" in meta["error"]

    calls.clear()
    enriched, warn = enrich_linkedin_job_descriptions(
        ["123456789", "987654321", "111222333"],
        max_detail_seconds=0.0,
        session=MultiCardSession(),
        sleep_fn=lambda _s: None,
    )
    assert len(enriched) == 1
    assert "zaman bütçesi" in warn
