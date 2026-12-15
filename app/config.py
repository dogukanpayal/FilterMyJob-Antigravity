"""Uygulama ayarları ve dosya yolları yapılandırması."""

from __future__ import annotations

from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
ENV_FILE_PATH = BASE_DIR / ".env"


class AppSettings(BaseSettings):
    """Sabit çevre yapılandırması."""

    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE_PATH),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    jobspy_proxies: str = ""
    app_host: str = "127.0.0.1"
    app_port: int = 8000
    db_path: Path = DATA_DIR / "jobs.db"
    profile_path: Path = DATA_DIR / "profile.json"


settings = AppSettings()
