"""Çoklu kaynak iş ilanı toplayıcı bağlayıcıları ve ortak yardımcı araçlar."""

from __future__ import annotations

import re

from app.config import settings

_CRED_IN_URL_RE = re.compile(r"(https?|socks5h?|socks4)://[^/\s@]+@", re.IGNORECASE)


def redact_secrets_in_error(text: str) -> str:
    """Hata mesajlarındaki olası proxy kullanıcı/parola bilgilerini maskeler."""
    return _CRED_IN_URL_RE.sub(r"\1://***@", text or "")


def configured_proxies() -> list[str]:
    """Çevre değişkeninde tanımlı virgülle ayrılmış proxy adreslerini döner."""
    raw = settings.jobspy_proxies.strip()
    if not raw:
        return []
    return [p.strip() for p in raw.split(",") if p.strip()]
