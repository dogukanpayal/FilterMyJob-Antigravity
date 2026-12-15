"""FastAPI uç noktaları, dinamik şehir ayarları, iş havuzları ve pipeline entegrasyon testleri."""

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.db import get_conn, utc_now_iso
from app.main import create_app
from app.models import RawJobListing
from app.services.pipeline import execute_scan_run


def _client(tmp_path: Path) -> TestClient:
    app = create_app(
        db_path=tmp_path / "test_jobs.db",
        profile_path=tmp_path / "profile.json",
    )
    return TestClient(app)


def test_profile_settings_import_and_ag_bridge_flow(tmp_path: Path):
    with _client(tmp_path) as client:
        h = client.get("/api/health").json()
        assert h["status"] == "ok"
        assert h["active_profile"] is False

        prof_resp = client.put(
            "/api/profile",
            json={
                "full_name": "Örnek Aday",
                "headline": "Junior Software & Backend Developer",
                "experience_years": 1.0,
                "seniority_level": "Junior",
                "education": "Örnek Üniversitesi",
                "target_titles": ["Backend Developer", "Python Developer"],
                "primary_skills": ["Python", "FastAPI", "PostgreSQL"],
                "secondary_skills": ["React", "Node.js", "Docker"],
                "exclude_signals": ["Senior", "5+ years"],
                "languages": ["Türkçe", "İngilizce"],
                "summary": "Junior Python geliştirici.",
                "suggested_queries": ["Backend Developer", "Python Developer"],
                "sync_keywords": True,
            },
        )
        assert prof_resp.status_code == 200
        assert prof_resp.json()["active"] is True
        assert client.get("/api/settings").json()["keywords"] == ["Backend Developer", "Python Developer"]

        put_set = client.put(
            "/api/settings",
            json={
                "keywords": ["Backend Developer", "Python Developer"],
                "sources": ["linkedin", "himalayas"],
                "office_cities": ["İzmir"],
                "hours_old": 72,
                "max_results_per_query": 20,
                "include_global_remote": True,
                "include_hybrid": True,
                "only_target_cities_in_office": True,
            },
        )
        assert put_set.status_code == 200
        assert put_set.json()["office_cities"] == ["İzmir"]
        assert "has_gemini_key" not in put_set.json()

        izmir_job = client.post(
            "/api/jobs/import",
            json={
                "title": "Backend & Python Developer",
                "company": "Ege Yazılım",
                "location": "İzmir, Türkiye",
                "work_mode_hint": "in_office",
                "description": "İzmir merkez ofisimizde Python, FastAPI, PostgreSQL bilen geliştirici arıyoruz.",
            },
        ).json()
        assert izmir_job["rule_passed"] is True
        assert izmir_job["scope_category"] == "local_office"
        assert izmir_job["fit_score"] >= 70
        assert izmir_job["scoring_engine"] == "profile_prematch"

        ist_job = client.post(
            "/api/jobs/import",
            json={
                "title": "Backend Developer",
                "company": "Boğaz Tech",
                "location": "İstanbul, Türkiye",
                "work_mode_hint": "in_office",
                "description": "İstanbul Maslak ofisimizde tam zamanlı çalışma.",
            },
        ).json()
        assert ist_job["rule_passed"] is False
        assert ist_job["is_rejected"] is True

        # Şehirler güncellenince Antigravity onaylı olmayan mevcut ilanlar otomatik yeniden sınıflandırılmalı
        client.put(
            "/api/settings",
            json={
                "keywords": ["Backend Developer", "Python Developer"],
                "sources": ["linkedin"],
                "office_cities": ["İstanbul"],
            },
        )
        ist_after = client.get(f"/api/jobs/{ist_job['id']}").json()
        izmir_after = client.get(f"/api/jobs/{izmir_job['id']}").json()
        assert ist_after["rule_passed"] is True
        assert izmir_after["rule_passed"] is False

        imp_eval = client.post(
            "/api/jobs/import-evaluations",
            json={
                "evaluations": [
                    {
                        "job_id": ist_job["id"],
                        "fit_score": 93,
                        "fit_summary": "Antigravity: Python ve FastAPI tecrübenle birebir uyumlu.",
                        "matched_skills": ["Python", "FastAPI", "PostgreSQL"],
                        "missing_skills": [],
                        "risk_note": "Mükemmel yerel eşleşme.",
                    }
                ]
            },
        ).json()
        assert imp_eval["updated"] == 1

        sana_uygun = client.get("/api/jobs?scope=sana_uygun").json()
        assert sana_uygun["total"] == 1
        assert sana_uygun["items"][0]["scoring_engine"] == "antigravity"
        assert sana_uygun["counts"]["pending_ai"] == 1
        assert sana_uygun["counts"]["rejected"] == 1


def test_scan_pipeline_preserves_antigravity_evaluations_and_buckets(tmp_path: Path):
    db_file = tmp_path / "pipeline.db"
    prof_file = tmp_path / "profile.json"

    with TestClient(create_app(db_path=db_file, profile_path=prof_file)) as client:
        client.put(
            "/api/profile",
            json={
                "full_name": "Örnek Aday",
                "headline": "Junior Backend Developer",
                "experience_years": 1.0,
                "seniority_level": "Junior",
                "target_titles": ["Backend Developer", "Full Stack Developer"],
                "primary_skills": ["Python", "FastAPI", "PostgreSQL"],
                "secondary_skills": ["React", "Node.js", "Docker"],
                "exclude_signals": ["Senior", "10+ years"],
            },
        )
        client.put(
            "/api/settings",
            json={
                "keywords": ["Backend Developer"],
                "sources": ["linkedin", "himalayas", "remotive"],
                "office_cities": ["Bursa"],
            },
        )

        mock_himalayas = [
            RawJobListing(
                external_id="him-1",
                source="himalayas",
                title="Remote Python & FastAPI Developer",
                company="Global Co",
                location_raw="Worldwide (Remote)",
                url="https://example.com/jobs/1?utm_source=test",
                description="Looking for Python, FastAPI and PostgreSQL experience. Fully remote.",
                source_is_remote=True,
                source_work_type="remote",
            )
        ]
        mock_linkedin = (
            [
                RawJobListing(
                    external_id="li-1",
                    source="linkedin",
                    title="Full Stack Developer (React / Node.js)",
                    company="Bursa Tech",
                    location_raw="Bursa, Türkiye",
                    url="https://linkedin.com/jobs/view/123",
                    description="Bursa ofisimizde React, Node.js, PostgreSQL ve Docker bilen geliştirici.",
                    source_work_type="On-site",
                ),
                RawJobListing(
                    external_id="li-2",
                    source="linkedin",
                    title="Backend Developer",
                    company="Ankara Corp",
                    location_raw="Ankara, Türkiye",
                    url="https://linkedin.com/jobs/view/456",
                    description="Ankara ofisten çalışma.",
                    source_work_type="On-site",
                ),
            ],
            {"fetched": 2, "passed": 0, "error": ""},
        )

        with (
            patch("app.services.pipeline.fetch_himalayas_jobs", new=AsyncMock(return_value=mock_himalayas)),
            patch("app.services.pipeline.fetch_remotive_jobs", new=AsyncMock(side_effect=RuntimeError("Timeout"))),
            patch("app.services.pipeline.fetch_linkedin_search_cards", return_value=mock_linkedin),
        ):
            with get_conn(db_file) as conn:
                cur = conn.execute("INSERT INTO scan_runs (started_at, status) VALUES (?, 'running')", (utc_now_iso(),))
                scan_id_1 = int(cur.lastrowid)

            res1 = asyncio.run(execute_scan_run(scan_id=scan_id_1, db_path=db_file, profile_path=prof_file))
            assert res1["status"] == "partial"
            assert res1["fetched_count"] == 3
            assert res1["rule_passed_count"] == 2
            assert res1["scored_count"] == 3

            first_job_id = client.get("/api/jobs?scope=sana_uygun").json()["items"][0]["id"]
            client.post(
                "/api/jobs/import-evaluations",
                json={
                    "evaluations": [
                        {
                            "job_id": first_job_id,
                            "fit_score": 95,
                            "fit_summary": "Antigravity özel değerlendirmesi korunmalı.",
                            "matched_skills": ["Python"],
                            "missing_skills": [],
                            "risk_note": "Yok",
                        }
                    ]
                },
            )

            with get_conn(db_file) as conn:
                cur = conn.execute("INSERT INTO scan_runs (started_at, status) VALUES (?, 'running')", (utc_now_iso(),))
                scan_id_2 = int(cur.lastrowid)
            asyncio.run(execute_scan_run(scan_id=scan_id_2, db_path=db_file, profile_path=prof_file))

        job_check = client.get(f"/api/jobs/{first_job_id}").json()
        assert job_check["scoring_engine"] == "antigravity"
        assert job_check["fit_score"] == 95
        assert client.get("/api/jobs?scope=all_fetched").json()["total"] == 3
        assert client.get("/api/jobs?scope=rejected").json()["total"] == 1


def test_scan_crash_recovery_redacts_secrets_and_releases_lock(tmp_path: Path):
    db_file = tmp_path / "crash.db"
    prof_file = tmp_path / "profile.json"

    with TestClient(create_app(db_path=db_file, profile_path=prof_file)) as client:
        with get_conn(db_file) as conn:
            cur = conn.execute("INSERT INTO scan_runs (started_at, status) VALUES (?, 'running')", (utc_now_iso(),))
            crash_scan_id = int(cur.lastrowid)

        secret_err = RuntimeError("Proxy http://user_secret:pw_secret@10.0.0.5:8080 failed")
        with patch("app.services.pipeline._load_search_config", side_effect=secret_err):
            out = asyncio.run(execute_scan_run(scan_id=crash_scan_id, db_path=db_file, profile_path=prof_file))

        assert out["status"] == "failed"
        assert "pw_secret" not in out["error_message"]
        assert "user_secret" not in out["error_message"]
        assert "http://***@" in out["error_message"]

        latest = client.get("/api/scans/latest").json()
        assert latest["scan"]["status"] == "failed"
        assert "pw_secret" not in latest["scan"]["error_message"]


def test_lifespan_clears_orphaned_running_scans_on_startup(tmp_path: Path):
    from app.db import init_db

    db_file = tmp_path / "orphan.db"
    prof_file = tmp_path / "profile.json"
    init_db(db_file)

    with get_conn(db_file) as conn:
        conn.execute("INSERT INTO scan_runs (started_at, status) VALUES (?, 'running')", (utc_now_iso(),))

    with TestClient(create_app(db_path=db_file, profile_path=prof_file)) as client:
        latest = client.get("/api/scans/latest").json()
        assert latest["scan"]["status"] == "failed"
        with patch("app.routers.scans.execute_scan_run", new=AsyncMock(return_value={})):
            res = client.post("/api/scans/run")
            assert res.status_code == 202
            assert res.json()["already_running"] is False


def test_delete_profile_resets_profile_and_database(tmp_path: Path):
    db_file = tmp_path / "reset.db"
    prof_file = tmp_path / "profile.json"

    with TestClient(create_app(db_path=db_file, profile_path=prof_file)) as client:
        client.put(
            "/api/profile",
            json={
                "full_name": "Örnek Aday",
                "headline": "Junior Software Developer",
                "experience_years": 1.0,
                "target_titles": ["Backend Developer"],
                "primary_skills": ["Python"],
            },
        )
        client.put(
            "/api/settings",
            json={
                "keywords": ["Backend Developer"],
                "sources": ["linkedin"],
                "office_cities": ["Ankara"],
            },
        )
        client.post(
            "/api/jobs/import",
            json={
                "title": "Python Developer",
                "company": "Test Co",
                "location": "Ankara, Türkiye",
                "work_mode_hint": "in_office",
                "description": "Ankara ofisimizde Python ile backend geliştirme.",
            },
        )
        assert prof_file.exists()
        assert client.get("/api/jobs?scope=all_fetched").json()["total"] == 1

        with patch("app.routers.profile.is_scan_locked", return_value=True):
            locked_resp = client.delete("/api/profile")
            assert locked_resp.status_code == 409

        reset_resp = client.delete("/api/profile?clear_jobs=true")
        assert reset_resp.status_code == 200
        body = reset_resp.json()
        assert body["active"] is False
        assert body["profile_deleted"] is True
        assert body["jobs_cleared"] is True
        assert not prof_file.exists()
        assert client.get("/api/profile").json()["active"] is False
        assert client.get("/api/jobs?scope=all_fetched").json()["total"] == 0
        assert client.get("/api/settings").json()["office_cities"] == []

        second_resp = client.delete("/api/profile?clear_jobs=true")
        assert second_resp.status_code == 200
        assert second_resp.json()["profile_deleted"] is False


def test_settings_region_days_and_ag_bridge_config(tmp_path: Path):
    from scripts.ag_bridge import cmd_config

    db_file = tmp_path / "cfg.db"
    prof_file = tmp_path / "profile.json"

    with TestClient(create_app(db_path=db_file, profile_path=prof_file)) as client:
        s0 = client.get("/api/settings").json()
        assert s0["sources"] == ["linkedin"]
        assert s0["office_cities"] == []
        assert s0["local_days"] == 30
        assert s0["tr_days"] == 30
        assert s0["global_days"] == 30

        r_put = client.put(
            "/api/settings",
            json={
                "keywords": ["Mobile Developer", "Backend Developer"],
                "sources": ["linkedin", "remotive"],
                "office_cities": ["İzmir", "Ankara"],
                "local_days": 30,
                "tr_days": 14,
                "global_days": 7,
            },
        )
        assert r_put.status_code == 200
        assert r_put.json()["office_cities"] == ["İzmir", "Ankara"]
        assert r_put.json()["tr_days"] == 14
        assert r_put.json()["global_days"] == 7

        cfg_out = cmd_config(db_file, all_days=7, sources=["linkedin"], office_cities=[])
        assert cfg_out["local_days"] == 7
        assert cfg_out["tr_days"] == 7
        assert cfg_out["global_days"] == 7
        assert cfg_out["sources"] == ["linkedin"]
        assert cfg_out["office_cities"] == []
        assert client.get("/api/settings").json()["office_cities"] == []


def test_list_jobs_filters_by_fetched_at_window(tmp_path: Path):
    from datetime import datetime, timedelta, timezone

    db_file = tmp_path / "fetched_window.db"
    prof_file = tmp_path / "profile.json"
    now = datetime.now(timezone.utc).replace(microsecond=0)

    with TestClient(create_app(db_path=db_file, profile_path=prof_file)) as client:
        with get_conn(db_file) as conn:
            samples = [
                ("k-recent", "2026-10-01", (now - timedelta(minutes=20)).isoformat(), "Yeni Çekilen (Eski İlan Tarihli)"),
                ("k-day", "2026-12-07", (now - timedelta(hours=10)).isoformat(), "10 Saat Önce Çekilen"),
                ("k-week", "2026-12-08", (now - timedelta(days=5)).isoformat(), "5 Gün Önce Çekilen"),
                ("k-old", "2026-12-08", (now - timedelta(days=20)).isoformat(), "20 Gün Önce Çekilen"),
            ]
            for idx, (key, posted_at, fetched_at, title) in enumerate(samples, start=1):
                conn.execute(
                    """
                    INSERT INTO jobs (
                        dedup_key, external_id, source, title, company, location_raw, country, city,
                        url, apply_url, description, salary_raw, posted_at, fetched_at,
                        work_mode, scope_category, rule_passed, rule_reason,
                        fit_score, scoring_engine, updated_at
                    ) VALUES (?, ?, 'linkedin', ?, 'Test Co', 'Türkiye', '', '', '', '', '', '', ?, ?, 'remote', 'tr_remote', 1, 'ok', 80, 'antigravity', ?)
                    """,
                    (key, str(idx), title, posted_at, fetched_at, fetched_at),
                )

        assert client.get("/api/jobs?scope=all_fetched&fetched_within=all").json()["total"] == 4
        h1 = client.get("/api/jobs?scope=all_fetched&fetched_within=1h").json()
        assert h1["total"] == 1
        assert h1["items"][0]["title"] == "Yeni Çekilen (Eski İlan Tarihli)"

        h24 = client.get("/api/jobs?scope=all_fetched&fetched_within=24h").json()
        assert h24["total"] == 2

        d7 = client.get("/api/jobs?scope=all_fetched&fetched_within=7d").json()
        assert d7["total"] == 3

        d30 = client.get("/api/jobs?scope=all_fetched&fetched_within=30d").json()
        assert d30["total"] == 4
        assert client.get("/api/jobs?scope=all_fetched&fetched_within=invalid").status_code == 422


def test_sana_uygun_new_excludes_acted_while_sana_uygun_keeps_reviewed_saved_applied(tmp_path: Path):
    from datetime import datetime, timezone

    db_file = tmp_path / "unprocessed_queue.db"
    prof_file = tmp_path / "profile.json"
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()

    with TestClient(create_app(db_path=db_file, profile_path=prof_file)) as client:
        with get_conn(db_file) as conn:
            for idx, title in enumerate(["İlan Yeni", "İlan Kayıt", "İlan Başvuru", "İlan Geç", "İlan Gizle"], start=1):
                conn.execute(
                    """
                    INSERT INTO jobs (
                        dedup_key, external_id, source, title, company, location_raw, country, city,
                        url, apply_url, description, salary_raw, posted_at, fetched_at,
                        work_mode, scope_category, rule_passed, rule_reason,
                        fit_score, scoring_engine, updated_at
                    ) VALUES (?, ?, 'linkedin', ?, 'Test Co', 'Türkiye', '', '', '', '', '', '', ?, ?, 'remote', 'tr_remote', 1, 'ok', 85, 'antigravity', ?)
                    """,
                    (f"k-{idx}", str(idx), title, now, now, now),
                )

        r0 = client.get("/api/jobs?scope=sana_uygun_new").json()
        assert r0["total"] == 5
        assert r0["counts"]["sana_uygun_new"] == 5
        assert r0["counts"]["sana_uygun"] == 5

        ids = {item["title"]: item["id"] for item in r0["items"]}
        assert client.patch(f"/api/jobs/{ids['İlan Kayıt']}/status", json={"user_status": "saved"}).status_code == 200
        assert client.patch(f"/api/jobs/{ids['İlan Başvuru']}/status", json={"user_status": "applied"}).status_code == 200
        assert client.patch(f"/api/jobs/{ids['İlan Geç']}/status", json={"user_status": "reviewed"}).status_code == 200
        assert client.patch(f"/api/jobs/{ids['İlan Gizle']}/status", json={"user_status": "hidden"}).status_code == 200

        q_new = client.get("/api/jobs?scope=sana_uygun_new").json()
        assert q_new["total"] == 1
        assert q_new["items"][0]["title"] == "İlan Yeni"
        assert q_new["counts"]["sana_uygun_new"] == 1

        q_all = client.get("/api/jobs?scope=sana_uygun").json()
        assert q_all["total"] == 4
        assert q_all["counts"]["sana_uygun"] == 4
        remaining_titles = {j["title"] for j in q_all["items"]}
        assert remaining_titles == {"İlan Yeni", "İlan Kayıt", "İlan Başvuru", "İlan Geç"}

        assert client.patch(f"/api/jobs/{ids['İlan Geç']}/status", json={"user_status": "new"}).status_code == 200
        assert client.get("/api/jobs?scope=sana_uygun_new").json()["total"] == 2
