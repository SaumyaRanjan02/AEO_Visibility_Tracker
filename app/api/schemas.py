from __future__ import annotations

from typing import Dict, List, Optional

from pydantic import BaseModel, EmailStr, Field, field_validator

from app.models import INTENTS


def _clean_list(v: List[str], max_items: int, max_len: int = 100) -> List[str]:
    out: List[str] = []
    for x in v:
        x = x.strip()
        if x and x.lower() not in [o.lower() for o in out]:
            out.append(x[:max_len])
    return out[:max_items]


class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=200)
    company_name: str = Field(min_length=1, max_length=200)
    brand_name: str = Field(min_length=1, max_length=200)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=200)


class PlatformIn(BaseModel):
    provider: str
    model: str = Field(min_length=1, max_length=100, pattern=r"^[\w.\-:/]+$")


class SettingsIn(BaseModel):
    brand_name: str = Field(min_length=1, max_length=200)
    brand_domain: str = Field(default="", max_length=200)
    brand_aliases: List[str] = Field(default_factory=list)
    competitors: List[str] = Field(default_factory=list)
    platforms: List[PlatformIn] = Field(default_factory=list, max_length=6)
    reader_provider: str = ""
    reader_model: str = Field(default="", max_length=100)
    samples_per_prompt: int = Field(default=3, ge=1, le=10)
    max_calls_per_run: int = Field(default=500, ge=1, le=5000)
    schedule_enabled: bool = False
    schedule_weekday: int = Field(default=0, ge=0, le=6)
    schedule_hour_utc: int = Field(default=0, ge=0, le=23)
    alert_threshold_pts: float = Field(default=10.0, ge=1, le=50)

    @field_validator("brand_aliases")
    @classmethod
    def _a(cls, v: List[str]) -> List[str]:
        return _clean_list(v, 30)

    @field_validator("competitors")
    @classmethod
    def _c(cls, v: List[str]) -> List[str]:
        return _clean_list(v, 50)


class KeyIn(BaseModel):
    api_key: str = Field(min_length=8, max_length=500)

    @field_validator("api_key")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if any(ch.isspace() for ch in v):
            raise ValueError("API key must not contain whitespace")
        return v


class PromptIn(BaseModel):
    code: str = Field(min_length=1, max_length=40, pattern=r"^[\w\-]+$")
    text: str = Field(min_length=3, max_length=1000)
    intent: str
    active: bool = True

    @field_validator("intent")
    @classmethod
    def _i(cls, v: str) -> str:
        v = v.strip().lower()
        if v not in INTENTS:
            raise ValueError("intent must be one of %s" % ", ".join(INTENTS))
        return v


class PromptCsvIn(BaseModel):
    csv: str = Field(max_length=500_000)


class UserIn(BaseModel):
    email: EmailStr
    password: str
    role: str = "member"

    @field_validator("role")
    @classmethod
    def _r(cls, v: str) -> str:
        if v not in ("admin", "member"):
            raise ValueError("role must be admin or member")
        return v
