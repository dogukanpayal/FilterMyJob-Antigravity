"""Aday Profili (profile.json), ön eşleştirici ve Antigravity CLI köprü testleri."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.db import get_conn, init_db, utc_now_iso
from app.models import (
    AntigravityEvaluationBatch,
    AntigravityJobEvaluationItem,
    CandidateProfile,
    ManualJobImportRequest,
    RawJobListing,
)
from app.services.evaluations import apply_antigravity_evaluations
from app.services.profile_store import load_profile, profile_fingerprint, save_profile
from app.services.scorer import score_job_against_profile
from scripts.ag_bridge import (
    cmd_apply_evaluations,
    cmd_config,
    cmd_export_pending,
    cmd_save_profile,
    cmd_stats,
)


def _sample_profile() -> CandidateProfile:
    return CandidateProfile(
        full_name="Örnek Aday",
        headline="Junior Software & Backend Developer",
        experience_years=1.0,
        seniority_level="Junior",
        education="Örnek Üniversitesi — Bilgisayar Mühendisliği",
        target_titles=["Software Developer", "Backend Developer", "Python Developer"],
        primary_skills=["Python", "FastAPI", "PostgreSQL", "REST API"],
        secondary_skills=["Docker", "Git", "React"],
        exclude_signals=["Senior", "Principal", "5+ years", "5+ yıl"],
        summary="Junior Python & Backend geliştirici.",
        suggested_queries=["Software Developer", "Backend Developer", "Python Developer"],
    )


def test_profile_save_load_and_fingerprint(tmp_path: Path):
    p_path = tmp_path / "profile.json"
    assert load_profile(p_path) is None

    saved = save_profile(_sample_profile(), p_path)
    assert saved.updated_at != ""
    loaded = load_profile(p_path)
    assert loaded is not None
    assert loaded.experience_years == 1.0
    assert "FastAPI" in loaded.primary_skills
    assert len(profile_fingerprint(loaded)) == 16


def test_profile_scorer_weights_primary_skills_and_penalizes_senior():
    profile = _sample_profile()

    py_job = RawJobListing(
        source="linkedin",
        title="Junior Backend Developer (Python / FastAPI)",
        company="Anadolu Yazılım",
        location_raw="Ankara, Türkiye",
        description="Python, FastAPI, PostgreSQL ve REST API ile backend geliştirme.",
    )
    good = score_job_against_profile(profile, py_job, "in_office", False, "")
    assert good.fit_score >= 75
    assert good.scoring_engine == "profile_prematch"
    assert "FastAPI" in good.matched_skills

    senior_job = RawJobListing(
        source="himalayas",
        title="Senior Principal Rust & Kubernetes Architect",
        company="Global Corp",
        location_raw="United States (Remote)",
        description="Requires 8+ years Rust, Kubernetes, Terraform, AWS. US work authorization required.",
    )
    weak = score_job_against_profile(profile, senior_job, "remote", True, "Yerel çalışma izni şartı")
    assert weak.fit_score < 40
    assert weak.requires_work_auth_or_relocation is True


def test_ag_bridge_setup_export_and_apply_evaluations(tmp_path: Path):
    db_file = tmp_path / "bridge.db"
    prof_file = tmp_path / "profile.json"
    prof_draft = tmp_path / "profile_draft.json"
    out_file = tmp_path / "pending.json"
    eval_file = tmp_path / "evals.json"

    prof_draft.write_text(_sample_profile().model_dump_json(), encoding="utf-8")
    save_res = cmd_save_profile(prof_draft, db_file, prof_file)
    assert save_res["synced_keywords"] == ["Software Developer", "Backend Developer", "Python Developer"]

    cfg_res = cmd_config(db_file, office_cities=["Ankara", "İzmir"], all_days=14)
    assert cfg_res["office_cities"] == ["Ankara", "İzmir"]
    assert cfg_res["local_days"] == 14

    now = utc_now_iso()
    with get_conn(db_file) as conn:
        conn.execute(
            """
            INSERT INTO jobs (
                dedup_key, source, title, company, location_raw, url, apply_url, description,
                fetched_at, work_mode, scope_category, rule_passed, rule_reason,
                fit_score, scoring_engine, updated_at
            ) VALUES
            ('k1', 'linkedin', 'Python Developer', 'Ankara Co', 'Ankara, Türkiye', 'https://example.com/1', 'https://example.com/1', 'Python FastAPI', ?, 'in_office', 'local_office', 1, 'OK', 72, 'profile_prematch', ?),
            ('k2', 'himalayas', 'Remote Go Engineer', 'EU Co', 'Worldwide (Remote)', 'https://example.com/2', 'https://example.com/2', 'Must work from Berlin office 3 days', ?, 'remote', 'global_remote', 1, 'OK', 45, 'profile_prematch', ?)
            """,
            (now, now, now, now),
        )

    exp = cmd_export_pending(db_file, prof_file, out_file, limit=10)
    assert exp["exported_count"] == 2
    exported_data = json.loads(out_file.read_text(encoding="utf-8"))
    assert exported_data["profile"]["full_name"] == "Örnek Aday"
    assert exported_data["search_config"]["office_cities"] == ["Ankara", "İzmir"]
    assert len(exported_data["jobs"]) == 2

    eval_payload = {
        "evaluations": [
            {
                "job_id": exported_data["jobs"][0]["job_id"],
                "fit_score": 88,
                "fit_summary": "Python ve FastAPI tecrübenle birebir uyumlu.",
                "matched_skills": ["Python", "FastAPI"],
                "missing_skills": [],
                "risk_note": "Görüşmede API projeni vurgula.",
            },
            {
                "job_id": exported_data["jobs"][1]["job_id"],
                "fit_score": 25,
                "fit_summary": "Go ağırlıklı ve gizli Berlin ofis şartı içeriyor.",
                "matched_skills": [],
                "missing_skills": ["Go"],
                "risk_note": "Hedef şehirler dışı fiziksel ofis şartı tespit edildi.",
                "work_mode_override": "in_office",
                "rule_passed_override": False,
                "rule_reason_override": "Açıklamada Berlin ofis katılımı zorunlu tutulmuş.",
            },
        ]
    }
    eval_file.write_text(json.dumps(eval_payload, ensure_ascii=False), encoding="utf-8")
    res = cmd_apply_evaluations(eval_file, db_file, prof_file)
    assert res["updated"] == 2
    assert res["sana_uygun"] == 1
    assert res["rejected"] == 1

    stats = cmd_stats(db_file, prof_file)
    assert stats["pending_ag"] == 0
    assert stats["sana_uygun"] == 1
    assert stats["rejected"] == 1
    assert stats["office_cities"] == ["Ankara", "İzmir"]


def test_work_mode_override_synchronizes_rule_passed_without_explicit_flag(tmp_path: Path):
    db_file = tmp_path / "override.db"
    prof_file = tmp_path / "profile.json"
    init_db(db_file)
    save_profile(_sample_profile(), prof_file)

    now = utc_now_iso()
    with get_conn(db_file) as conn:
        cur = conn.execute(
            """
            INSERT INTO jobs (
                dedup_key, source, title, company, location_raw, url, apply_url, description,
                fetched_at, work_mode, scope_category, rule_passed, rule_reason,
                fit_score, scoring_engine, updated_at
            ) VALUES ('k-ovr', 'himalayas', 'Python Engineer', 'Berlin Co', 'Berlin, Germany',
                      'https://example.com/ovr', 'https://example.com/ovr', 'Berlin office required',
                      ?, 'remote', 'global_remote', 1, 'Remote', 70, 'profile_prematch', ?)
            """,
            (now, now),
        )
        job_id = int(cur.lastrowid)

    batch_reject = AntigravityEvaluationBatch(
        evaluations=[
            AntigravityJobEvaluationItem(
                job_id=job_id,
                fit_score=30,
                fit_summary="İlan aslında Berlin ofis katılımı gerektiriyor.",
                work_mode_override="in_office",
            )
        ]
    )
    apply_antigravity_evaluations(batch_reject, db_file, prof_file)
    with get_conn(db_file) as conn:
        row = conn.execute("SELECT scope_category, rule_passed FROM jobs WHERE id = ?", (job_id,)).fetchone()
    assert row["scope_category"] == "rejected_location"
    assert row["rule_passed"] == 0

    batch_restore = AntigravityEvaluationBatch(
        evaluations=[
            AntigravityJobEvaluationItem(
                job_id=job_id,
                fit_score=82,
                fit_summary="Güncel bilgiye göre tamamen remote çalışmaya açık.",
                work_mode_override="remote",
            )
        ]
    )
    apply_antigravity_evaluations(batch_restore, db_file, prof_file)
    with get_conn(db_file) as conn:
        row2 = conn.execute("SELECT scope_category, rule_passed FROM jobs WHERE id = ?", (job_id,)).fetchone()
    assert row2["scope_category"] == "global_remote"
    assert row2["rule_passed"] == 1


def test_pydantic_validation_hardening():
    with pytest.raises(ValidationError):
        CandidateProfile(full_name="   ", headline="Developer")

    req = ManualJobImportRequest(
        title="Backend Developer",
        company="Test Co",
        url="HTTPS://EXAMPLE.COM/job/1",
        description="Minimum 20 karakter uzunluğunda örnek iş ilanı metni.",
    )
    assert req.url == "HTTPS://EXAMPLE.COM/job/1"

    item = AntigravityJobEvaluationItem(
        job_id=1,
        fit_score=80,
        fit_summary="Yeterince uzun ve açıklayıcı değerlendirme özeti.",
        matched_skills=["  Python ", "python", "FastAPI  "],
        missing_skills=[" Go ", ""],
    )
    assert item.matched_skills == ["Python", "FastAPI"]
    assert item.missing_skills == ["Go"]

    with pytest.raises(ValidationError):
        AntigravityJobEvaluationItem(
            job_id=1,
            fit_score=80,
            fit_summary="Yeterince uzun ve açıklayıcı değerlendirme özeti.",
            matched_skills=["x" * 101],
        )
