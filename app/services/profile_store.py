"""Antigravity destekli yapılandırılmış aday profili (profile.json) yönetimi."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from app.config import settings
from app.db import utc_now_iso
from app.models import CandidateProfile


def resolve_profile_path(profile_path: Path | None = None) -> Path:
    """Varsayılan veya test amaçlı profil JSON yolunu döner."""
    return profile_path or settings.profile_path


def load_profile(profile_path: Path | None = None) -> CandidateProfile | None:
    """Diskteki profile.json dosyasını okur; yoksa None döner."""
    target = resolve_profile_path(profile_path)
    if not target.exists():
        return None
    raw = target.read_text(encoding="utf-8")
    return CandidateProfile.model_validate_json(raw)


def save_profile(profile: CandidateProfile, profile_path: Path | None = None) -> CandidateProfile:
    """Profili atomik şekilde JSON dosyasına kaydeder."""
    target = resolve_profile_path(profile_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    updated = profile.model_copy(update={"updated_at": utc_now_iso()})
    tmp_path = target.with_suffix(".json.tmp")
    tmp_path.write_text(
        json.dumps(updated.model_dump(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    tmp_path.replace(target)
    return updated


def delete_profile(profile_path: Path | None = None) -> bool:
    """Kayıtlı profile.json dosyasını varsa temizler."""
    target = resolve_profile_path(profile_path)
    tmp_path = target.with_suffix(".json.tmp")
    if tmp_path.exists():
        tmp_path.unlink(missing_ok=True)
    if target.exists():
        target.unlink()
        return True
    return False


def profile_fingerprint(profile: CandidateProfile) -> str:
    """Profil güncellendiğinde ön eşleşmeleri yenilemek için kararlı özet hash üretir."""
    payload = {
        "experience_years": profile.experience_years,
        "seniority_level": profile.seniority_level,
        "target_titles": profile.target_titles,
        "primary_skills": profile.primary_skills,
        "secondary_skills": profile.secondary_skills,
        "exclude_signals": profile.exclude_signals,
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:16]
