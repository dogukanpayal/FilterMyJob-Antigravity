"""Aday profiline göre hızlı ön eşleştirme puanlayıcısı (Antigravity değerlendirmesi öncesi taban puan)."""

from __future__ import annotations

import re

from app.models import CandidateProfile, HireProbabilityLabel, JobEvaluation, RawJobListing, WorkMode
from app.services.work_mode_filter import fold_text


def score_to_label(score: int) -> HireProbabilityLabel:
    """0-100 puanı işe alınma ihtimali etiketine dönüştürür."""
    if score >= 75:
        return "Yüksek"
    if score >= 50:
        return "Orta"
    if score >= 25:
        return "Düşük"
    return "Uygun Değil"


def _contains_term(folded_haystack: str, term: str) -> bool:
    clean = fold_text(term)
    if not clean:
        return False
    escaped = re.escape(clean)
    pattern = rf"(?<![a-z0-9]){escaped}(?![a-z0-9])"
    return bool(re.search(pattern, folded_haystack))


def _extract_required_years(job_text: str) -> int | None:
    folded = fold_text(job_text)
    matches = re.findall(
        r"(\d{1,2})\s*\+?\s*(?:years?|yrs?|yil)\s*(?:of\s+)?(?:experience|deneyim|tecrube)?",
        folded,
    )
    vals = [int(m) for m in matches if 1 <= int(m) <= 20]
    return max(vals) if vals else None


_COMMON_JOB_TECH = (
    "Python",
    "FastAPI",
    "Django",
    "Java",
    "Spring Boot",
    "C#",
    ".NET",
    "Go",
    "Rust",
    "PHP",
    "Laravel",
    "Flutter",
    "React Native",
    "Swift",
    "TypeScript",
    "Kubernetes",
    "Terraform",
    "AWS",
    "Azure",
    "Angular",
    "Vue.js",
)


def score_job_against_profile(
    profile: CandidateProfile,
    job: RawJobListing,
    detected_work_mode: WorkMode,
    visa_flag: bool,
    visa_note: str,
) -> JobEvaluation:
    """Net Aday Profili (profile.json) ile ilanı kıyaslayıp ön eşleşme puanı üretir."""
    job_full = f"{job.title}\n{job.location_raw}\n{job.description}"
    folded_job = fold_text(job_full)
    folded_title = fold_text(job.title)

    matched_primary = [s for s in profile.primary_skills if _contains_term(folded_job, s)]
    matched_secondary = [s for s in profile.secondary_skills if _contains_term(folded_job, s)]
    matched = matched_primary + [s for s in matched_secondary if s not in matched_primary]

    candidate_folded = {fold_text(s) for s in (profile.primary_skills + profile.secondary_skills)}
    missing = [
        tech
        for tech in _COMMON_JOB_TECH
        if fold_text(tech) not in candidate_folded and _contains_term(folded_job, tech)
    ]

    # 1. Beceri ağırlıklı uyum (45 puan — ana beceriler 2x ağırlıklı)
    weighted_hits = len(matched_primary) * 2 + len(matched_secondary)
    if weighted_hits > 0:
        # 6+ ağırlıklı eşleşme tam beceri puanına yaklaşır; eksikler oranı dengeler
        raw_skill = min(45, 16 + weighted_hits * 5)
        penalty_missing = min(14, len(missing) * 4)
        skill_pts = max(10, raw_skill - penalty_missing)
    else:
        skill_pts = 8 if missing else 14

    # 2. Unvan / Rol uyumu (25 puan)
    all_roles = [r for r in (profile.target_titles + profile.suggested_queries) if r]
    role_tokens = {
        t
        for r in all_roles
        for t in re.split(r"[^a-z0-9]+", fold_text(r))
        if len(t) > 2 and t not in {"developer", "engineer", "specialist", "gelistirici", "uzmani"}
    }
    title_tokens = {t for t in re.split(r"[^a-z0-9]+", folded_title) if len(t) > 2}

    if any(fold_text(r) in folded_title for r in all_roles):
        role_pts = 25
    elif title_tokens & role_tokens:
        role_pts = 20
    elif "developer" in folded_title or "engineer" in folded_title or "gelistirici" in folded_title:
        role_pts = 13
    else:
        role_pts = 5

    # 3. Kıdem, yıl ve dışlama sinyalleri (20 puan)
    req_years = _extract_required_years(job_full)
    cv_years = profile.experience_years
    exclude_hit = next(
        (sig for sig in profile.exclude_signals if _contains_term(folded_title, sig) or _contains_term(folded_job[:1200], sig)),
        None,
    )

    seniority_risk = ""
    if req_years is not None and cv_years is not None:
        gap = req_years - cv_years
        if gap <= 0.5:
            exp_pts = 20
        elif gap <= 2.0:
            exp_pts = 14
        elif gap <= 3.5:
            exp_pts = 7
            seniority_risk = f"İlan {req_years}+ yıl deneyim istiyor (Profil: {cv_years:g} yıl)."
        else:
            exp_pts = 1
            seniority_risk = f"Kıdem farkı yüksek: ilan {req_years}+ yıl deneyim talep ediyor."
    elif exclude_hit and profile.seniority_level == "Junior":
        exp_pts = 4
        seniority_risk = f"İlanda dışlama kriteri görüldü ({exclude_hit})."
    else:
        exp_pts = 16

    if exclude_hit and not seniority_risk and profile.seniority_level == "Junior":
        exp_pts = min(exp_pts, 6)
        seniority_risk = f"İlan kıdem düzeyi yüksek görünüyor ({exclude_hit})."

    # 4. Çalışma izni / lokasyon uygulanabilirliği (10 puan)
    feasibility_pts = 3 if visa_flag else 10

    total_score = max(0, min(100, skill_pts + role_pts + exp_pts + feasibility_pts))
    label = score_to_label(total_score)

    if matched:
        summary = (
            f"Ön eşleşme: {', '.join(matched[:4])} becerilerin ilanla örtüşüyor ({label} ihtimal)."
        )
    else:
        summary = "Ön eşleşme: doğrudan ana beceri eşleşmesi sınırlı görünüyor."

    if missing:
        summary += f" İlanda geçen farklı teknolojiler: {', '.join(missing[:3])}."

    risks: list[str] = []
    if not job.description.strip():
        summary = "Ön eşleşme (yalnızca başlık ve konum): İlan açıklaması henüz çekilemedi; sonraki taramada otomatik tamamlanır."
        risks.append("İlan detayı henüz çekilemedi; tekrar tarayarak tamamlayabilirsiniz.")
    if visa_flag and visa_note:
        risks.append(visa_note)
    if seniority_risk:
        risks.append(seniority_risk)
    if not risks and missing:
        risks.append(f"Profil dışı teknolojiler: {', '.join(missing[:3])}")
    if not risks:
        risks.append("Derin inceleme için Antigravity (/ilan-degerlendir) çalıştırılabilir.")

    return JobEvaluation(
        fit_score=total_score,
        hire_probability_label=label,
        detected_work_mode=detected_work_mode,
        requires_work_auth_or_relocation=visa_flag,
        visa_or_location_note=visa_note,
        fit_summary=summary,
        matched_skills=matched[:8],
        missing_skills=missing[:6],
        risk_note=risks[0],
        scoring_engine="profile_prematch",
    )
