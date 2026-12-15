"""Çalışma şekli ve dinamik hedef şehir + Hybrid/Remote kural motoru birim testleri."""

from app.models import RawJobListing
from app.services.work_mode_filter import evaluate_work_mode_policy


def _make_job(**kwargs) -> RawJobListing:
    defaults = {
        "source": "linkedin",
        "title": "Python Developer",
        "company": "Acme",
        "location_raw": "",
        "description": "Backend engineering role using Python and FastAPI for scalable services.",
    }
    defaults.update(kwargs)
    return RawJobListing(**defaults)


def test_configured_city_in_office_passes():
    job = _make_job(
        location_raw="Kadıköy, İstanbul, Türkiye",
        source_work_type="On-site",
        description="İstanbul Kadıköy ofisimizde tam zamanlı yazılım geliştirici arıyoruz.",
    )
    res = evaluate_work_mode_policy(job, target_cities=["İstanbul"])
    assert res.rule_passed is True
    assert res.work_mode == "in_office"
    assert res.scope_category == "local_office"


def test_arbitrary_city_passes_with_turkish_uppercase():
    job = _make_job(
        location_raw="BORNOVA, İZMİR",
        source_work_type="In-Office",
        description="İzmir Teknopark ofisimizde yüz yüze çalışma.",
    )
    res = evaluate_work_mode_policy(job, target_cities=["İzmir"])
    assert res.rule_passed is True
    assert res.scope_category == "local_office"


def test_non_target_city_in_office_is_rejected():
    job = _make_job(
        location_raw="İSTANBUL, TÜRKİYE",
        source_work_type="On-site",
        description="Levent ofisimizde haftanın 5 günü ofisten çalışma zorunludur.",
    )
    res = evaluate_work_mode_policy(job, target_cities=["Ankara"])
    assert res.rule_passed is False
    assert res.work_mode == "in_office"
    assert res.scope_category == "rejected_location"


def test_empty_target_cities_rejects_all_in_office_when_restricted():
    job = _make_job(
        location_raw="Ankara, Turkey (On-site)",
        source_work_type="On-site",
        description="Ankara ofisimizde tam zamanlı çalışma.",
    )
    res = evaluate_work_mode_policy(job, target_cities=[], only_target_cities_in_office=True)
    assert res.rule_passed is False
    assert res.scope_category == "rejected_location"


def test_all_cities_allowed_when_only_target_cities_toggle_is_false():
    job = _make_job(
        location_raw="Bursa, Türkiye",
        source_work_type="On-site",
        description="Bursa ofisimizde tam zamanlı çalışma.",
    )
    res = evaluate_work_mode_policy(
        job,
        target_cities=[],
        only_target_cities_in_office=False,
    )
    assert res.rule_passed is True
    assert res.scope_category == "local_office"


def test_remote_support_title_in_non_target_onsite_is_rejected():
    job = _make_job(
        title="Remote Support Engineer",
        location_raw="Ankara, Turkey (On-site)",
        source_work_type="On-site",
        description="Provide remote desktop support to enterprise clients from our Ankara office.",
    )
    res = evaluate_work_mode_policy(job, target_cities=["İzmir"])
    assert res.rule_passed is False
    assert res.work_mode == "in_office"
    assert res.scope_category == "rejected_location"


def test_negated_remote_in_non_target_city_is_rejected():
    job = _make_job(
        location_raw="İzmir, Türkiye",
        description="Bu pozisyon ofis içi çalışmadır. Uzaktan çalışma yoktur. Python ve SQL bilen adaylar.",
    )
    res = evaluate_work_mode_policy(job, target_cities=["İstanbul"])
    assert res.rule_passed is False
    assert res.work_mode == "in_office"


def test_non_target_tr_hybrid_passes_with_note():
    job = _make_job(
        location_raw="Istanbul, Turkey",
        source_work_type="Hybrid",
        description="Haftada 2 gün ofis, 3 gün evden hibrit çalışma düzeni.",
    )
    res = evaluate_work_mode_policy(job, target_cities=["Ankara"])
    assert res.rule_passed is True
    assert res.work_mode == "hybrid"
    assert res.scope_category == "tr_hybrid"
    assert res.visa_or_relocation_flag is True
    assert "Hybrid" in res.visa_note


def test_target_city_hybrid_passes_as_local_hybrid_without_outside_warning():
    job = _make_job(
        location_raw="Istanbul, Turkey",
        source_work_type="Hybrid",
        description="Haftada 2 gün ofis, 3 gün evden hibrit çalışma düzeni.",
    )
    res = evaluate_work_mode_policy(job, target_cities=["İstanbul"])
    assert res.rule_passed is True
    assert res.work_mode == "hybrid"
    assert res.scope_category == "local_hybrid"
    assert res.visa_or_relocation_flag is False


def test_global_hybrid_passes_with_warning():
    job = _make_job(
        location_raw="Berlin, Germany (Hybrid)",
        description="Hybrid model: 2 days in our Berlin office. Python & Docker experience.",
    )
    res = evaluate_work_mode_policy(job, target_cities=["İstanbul"])
    assert res.rule_passed is True
    assert res.work_mode == "hybrid"
    assert res.scope_category == "global_hybrid"
    assert res.visa_or_relocation_flag is True


def test_tr_remote_passes_cleanly():
    job = _make_job(
        location_raw="Turkey (Remote)",
        source_is_remote=True,
        description="Türkiye geneli tam zamanlı uzaktan çalışma imkanı.",
    )
    res = evaluate_work_mode_policy(job, target_cities=[])
    assert res.rule_passed is True
    assert res.work_mode == "remote"
    assert res.scope_category == "tr_remote"
    assert res.visa_or_relocation_flag is False


def test_global_remote_with_us_auth_flag():
    job = _make_job(
        source="himalayas",
        location_raw="United States (Remote)",
        source_is_remote=True,
        description="Fully remote role. Must be authorized to work in the United States without sponsorship.",
    )
    res = evaluate_work_mode_policy(job, target_cities=[])
    assert res.rule_passed is True
    assert res.scope_category == "global_remote"
    assert res.visa_or_relocation_flag is True
    assert "vize" in res.visa_note.lower()
