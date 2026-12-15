"""API, Aday Profili ve Antigravity değerlendirme köprüsü için katı Pydantic şemaları."""

from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field, field_validator


WorkMode = Literal["in_office", "hybrid", "remote", "unknown"]
ScopeCategory = Literal[
    "local_office",
    "local_hybrid",
    "tr_hybrid",
    "global_hybrid",
    "tr_remote",
    "global_remote",
    "needs_review",
    "rejected_location",
]
UserStatus = Literal["new", "saved", "applied", "reviewed", "hidden"]
HireProbabilityLabel = Literal["Yüksek", "Orta", "Düşük", "Uygun Değil"]
SourceName = Literal["linkedin", "indeed", "himalayas", "remotive", "arbeitnow"]
SeniorityLevel = Literal["Junior", "Mid-Level", "Senior", "Lead"]


def safe_http_url(raw_url: str) -> str:
    """Yalnızca güvenli http:// ve https:// URL'lerine izin verir."""
    val = (raw_url or "").strip()
    lowered = val.lower()
    if lowered.startswith("https://") or lowered.startswith("http://"):
        return val
    return ""


def _clean_str_list(items: list[str], max_item_len: int = 100) -> list[str]:
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in items:
        val = " ".join(str(raw).split()).strip()
        if not val:
            continue
        if len(val) > max_item_len:
            raise ValueError(f"Her öğe en fazla {max_item_len} karakter olabilir.")
        key = val.lower()
        if key not in seen:
            seen.add(key)
            cleaned.append(val)
    return cleaned


class CandidateProfile(BaseModel):
    """Antigravity veya kullanıcı tarafından doğrulanan net aday profili."""

    full_name: str = Field(..., min_length=2, max_length=120)
    headline: str = Field(..., min_length=2, max_length=160)
    experience_years: float | None = Field(default=1.0, ge=0.0, le=50.0)
    seniority_level: SeniorityLevel = "Junior"
    education: str = Field(default="", max_length=300)
    target_titles: list[str] = Field(default_factory=list, max_length=12)
    primary_skills: list[str] = Field(default_factory=list, max_length=30)
    secondary_skills: list[str] = Field(default_factory=list, max_length=40)
    exclude_signals: list[str] = Field(default_factory=list, max_length=30)
    languages: list[str] = Field(default_factory=list, max_length=10)
    summary: str = Field(default="", max_length=1500)
    suggested_queries: list[str] = Field(default_factory=list, max_length=12)
    updated_at: str = ""

    @field_validator("full_name", "headline", mode="before")
    @classmethod
    def strip_required_identity(cls, value: object) -> str:
        val = " ".join(str(value or "").split()).strip()
        if len(val) < 2:
            raise ValueError("Bu alan en az 2 geçerli karakter içermelidir.")
        return val

    @field_validator("education", "summary", mode="before")
    @classmethod
    def strip_optional_text(cls, value: object) -> str:
        return str(value or "").strip()

    @field_validator(
        "target_titles",
        "primary_skills",
        "secondary_skills",
        "exclude_signals",
        "languages",
        "suggested_queries",
    )
    @classmethod
    def sanitize_lists(cls, value: list[str]) -> list[str]:
        return _clean_str_list(value, max_item_len=100)


class CandidateProfileUpdate(CandidateProfile):
    """Web panelinden aday profili güncelleme isteği."""

    sync_keywords: bool = True


class SearchSettingsUpdate(BaseModel):
    """Arama, hedef şehir ve kapsam ayarları güncelleme şeması."""

    keywords: list[str] = Field(..., min_length=1, max_length=12)
    sources: list[SourceName] = Field(..., min_length=1, max_length=5)
    office_cities: list[str] = Field(default_factory=list, max_length=10)
    hours_old: int = Field(default=720, ge=1, le=720)
    local_days: int = Field(default=30, ge=1, le=30)
    tr_days: int = Field(default=30, ge=1, le=30)
    global_days: int = Field(default=30, ge=1, le=30)
    max_results_per_query: int = Field(default=25, ge=5, le=100)
    include_global_remote: bool = True
    include_hybrid: bool = True
    only_target_cities_in_office: bool = True

    @field_validator("keywords")
    @classmethod
    def clean_keywords(cls, items: list[str]) -> list[str]:
        cleaned = _clean_str_list(items, max_item_len=100)
        if not cleaned:
            raise ValueError("En az bir geçerli arama anahtar kelimesi girilmelidir.")
        return cleaned

    @field_validator("office_cities")
    @classmethod
    def clean_office_cities(cls, items: list[str]) -> list[str]:
        return _clean_str_list(items, max_item_len=80)


class JobStatusPatch(BaseModel):
    """İlan takip durumu ve kişisel not güncellemesi."""

    user_status: UserStatus
    user_notes: str | None = Field(default=None, max_length=5000)


class ManualJobImportRequest(BaseModel):
    """Dışarıdan (ör. Kariyer.net veya doğrudan bağlantı) tekil ilan ekleme isteği."""

    title: str = Field(..., min_length=2, max_length=200)
    company: str = Field(..., min_length=1, max_length=200)
    location: str = Field(default="", max_length=200)
    url: str = Field(default="", max_length=1000)
    work_mode_hint: WorkMode = "unknown"
    description: str = Field(..., min_length=20, max_length=30_000)

    @field_validator("url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        val = value.strip()
        lowered = val.lower()
        if val and not (lowered.startswith("https://") or lowered.startswith("http://")):
            raise ValueError("URL yalnızca http:// veya https:// ile başlayabilir.")
        return val


class RawJobListing(BaseModel):
    """Toplayıcı kaynaklardan gelen normalize edilmiş ham ilan."""

    external_id: str = ""
    source: str
    title: str
    company: str
    location_raw: str = ""
    country: str = ""
    city: str = ""
    url: str = ""
    apply_url: str = ""
    description: str = ""
    salary_raw: str = ""
    posted_at: str = ""
    source_is_remote: bool | None = None
    source_work_type: str = ""

    @field_validator("url", "apply_url", mode="before")
    @classmethod
    def sanitize_external_urls(cls, value: object) -> str:
        return safe_http_url(str(value or ""))


class WorkModeDecision(BaseModel):
    """Çalışma şekli ve dinamik şehir + Hybrid/Remote kural motoru kararı."""

    work_mode: WorkMode
    scope_category: ScopeCategory
    rule_passed: bool
    rule_reason: str
    visa_or_relocation_flag: bool = False
    visa_note: str = ""


class JobEvaluation(BaseModel):
    """Aday profili ile ilan arasındaki işe alınma ihtimali değerlendirmesi."""

    fit_score: int = Field(..., ge=0, le=100)
    hire_probability_label: HireProbabilityLabel
    detected_work_mode: WorkMode = "unknown"
    requires_work_auth_or_relocation: bool = False
    visa_or_location_note: str = ""
    fit_summary: str
    matched_skills: list[str] = Field(default_factory=list)
    missing_skills: list[str] = Field(default_factory=list)
    risk_note: str = ""
    scoring_engine: Literal["antigravity", "profile_prematch"] = "profile_prematch"


class AntigravityJobEvaluationItem(BaseModel):
    """Antigravity tarafından üretilen tekil ilan değerlendirme kaydı."""

    job_id: int = Field(..., ge=1)
    fit_score: int = Field(..., ge=0, le=100)
    fit_summary: str = Field(..., min_length=5, max_length=1500)
    matched_skills: list[str] = Field(default_factory=list, max_length=12)
    missing_skills: list[str] = Field(default_factory=list, max_length=12)
    risk_note: str = Field(default="", max_length=600)
    work_mode_override: WorkMode | None = None
    rule_passed_override: bool | None = None
    rule_reason_override: str | None = Field(default=None, max_length=300)
    visa_or_relocation_flag: bool | None = None
    visa_note: str | None = Field(default=None, max_length=400)

    @field_validator("matched_skills", "missing_skills")
    @classmethod
    def sanitize_eval_skills(cls, value: list[str]) -> list[str]:
        return _clean_str_list(value, max_item_len=100)


class AntigravityEvaluationBatch(BaseModel):
    """Antigravity değerlendirme toplu aktarım şeması."""

    evaluations: list[AntigravityJobEvaluationItem] = Field(..., min_length=1, max_length=200)
