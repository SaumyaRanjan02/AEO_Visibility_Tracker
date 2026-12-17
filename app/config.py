from __future__ import annotations

import base64
from functools import lru_cache
from typing import Dict, List, Tuple

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict



class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AEO_", env_file=".env", extra="ignore")

    env: str = "development"
    # Secrets: REQUIRED, read only from the environment / .env (never hardcoded).
    secret_key: str
    encryption_keys: str  # "v1:<b64>,v2:<b64>"; first entry encrypts
    # Provider API endpoints (from .env; override for proxies/regional endpoints).
    openai_base_url: str
    perplexity_base_url: str
    anthropic_base_url: str
    gemini_base_url: str
    database_url: str = "sqlite:///./aeo.db"
    cookie_secure: bool = False
    allow_registration: bool = True
    run_worker: bool = True
    mock_providers: bool = False
    session_hours: int = 12
    max_calls_per_run: int = 1000  # hard ceiling regardless of tenant setting
    request_timeout_s: float = 90.0
    collect_concurrency: int = 4
    call_delay_s: float = 0.2
    retry_backoff_s: float = 1.0
    max_retries: int = 3

    @property
    def is_prod(self) -> bool:
        return self.env.lower() == "production"

    def parsed_encryption_keys(self) -> List[Tuple[str, bytes]]:
        """Ordered list; first entry is the current (encrypting) key."""
        out: List[Tuple[str, bytes]] = []
        for part in [p.strip() for p in self.encryption_keys.split(",") if p.strip()]:
            ver, _, b64 = part.partition(":")
            key = base64.urlsafe_b64decode(b64.encode())
            if len(key) != 32:
                raise ValueError("encryption key %s must be 32 bytes" % ver)
            out.append((ver, key))
        return out

    @model_validator(mode="after")
    def _check(self) -> "Settings":
        if len(self.secret_key) < 32 or self.secret_key.startswith("change"):
            raise ValueError("AEO_SECRET_KEY must be a random value of 32+ characters (see .env.example)")
        if not self.parsed_encryption_keys():
            raise ValueError("AEO_ENCRYPTION_KEYS must be set (see .env.example)")
        for name in ("openai", "perplexity", "anthropic", "gemini"):
            url = getattr(self, name + "_base_url")
            if not url.startswith("https://"):
                raise ValueError("AEO_%s_BASE_URL must be an https:// URL" % name.upper())
            setattr(self, name + "_base_url", url.rstrip("/"))
        if self.is_prod:
            if not self.cookie_secure:
                raise ValueError("AEO_COOKIE_SECURE must be true in production")
            if self.mock_providers:
                raise ValueError("AEO_MOCK_PROVIDERS must be false in production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
