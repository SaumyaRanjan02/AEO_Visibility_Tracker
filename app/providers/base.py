from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import httpx

from app.config import get_settings


class ProviderError(Exception):
    def __init__(self, message: str, *, retryable: bool = False, auth: bool = False,
                 fatal: bool = False, quota: bool = False):
        super().__init__(message)
        self.quota = quota  # 429 "quota/billing": may be per-minute or a hard cap
        self.retryable = retryable
        self.auth = auth
        # fatal: every further call with this key/model will fail the same way (bad key,
        # unknown/retired model) -> stop calling this provider for the rest of the run.
        self.fatal = fatal or auth


@dataclass
class Answer:
    text: str
    citations: List[str] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0


class Provider(ABC):
    id: str = ""
    label: str = ""
    default_model: str = ""
    suggested_models: List[str] = []
    key_hint: str = ""  # shown in the settings UI
    can_search: bool = True  # can act as a tracked "platform"
    can_read: bool = True    # can act as the extraction "reader"

    # ---- public API -------------------------------------------------
    @abstractmethod
    def ask(self, question: str, model: str, api_key: str) -> Answer:
        """Ask the question exactly as given, with web search enabled."""

    @abstractmethod
    def complete_json(self, system: str, user: str, model: str, api_key: str) -> Answer:
        """Deterministic (temp 0) JSON-only completion used by the extraction reader."""

    @abstractmethod
    def validate(self, api_key: str) -> None:
        """Cheap call proving the key works. Raise ProviderError otherwise."""

    def list_models(self, api_key: str) -> List[str]:
        """Models this key can use right now. Falls back to the static suggestions."""
        return list(self.suggested_models)

    # ---- helpers -----------------------------------------------------
    def _post(self, url: str, key: str, json: Dict[str, Any], headers: Dict[str, str]) -> Dict[str, Any]:
        return self._request("POST", url, key, json=json, headers=headers)

    def _request(self, method: str, url: str, key: str, **kw: Any) -> Dict[str, Any]:
        try:
            r = httpx.request(method, url, timeout=get_settings().request_timeout_s, **kw)
        except httpx.TimeoutException:
            raise ProviderError("timeout contacting %s" % self.id, retryable=True)
        except httpx.HTTPError as e:
            raise ProviderError("network error contacting %s: %s" % (self.id, type(e).__name__),
                                retryable=True)
        if r.status_code >= 400:
            detail = ""
            try:
                body = r.json()
                err = body.get("error", body) if isinstance(body, dict) else body
                detail = err.get("message", "") if isinstance(err, dict) else str(err)
            except Exception:
                detail = r.text[:200]
            detail = (detail or "").replace(key, "***")[:200]
            msg = "%s returned %d: %s" % (self.id, r.status_code, detail)
            if r.status_code in (401, 403):
                raise ProviderError(msg, auth=True)
            if r.status_code == 404 or (r.status_code == 400 and "model" in detail.lower()):
                raise ProviderError(msg + " (check the model name in Settings)", fatal=True)
            if r.status_code == 429 and any(w in detail.lower() for w in ("quota", "billing", "credit")):
                raise ProviderError(msg + " (check plan/billing for this key)", retryable=True, quota=True)
            if r.status_code in (408, 409, 425, 429) or r.status_code >= 500:
                raise ProviderError(msg, retryable=True)
            raise ProviderError(msg)
        try:
            return r.json()
        except ValueError:
            raise ProviderError("%s returned non-JSON response" % self.id, retryable=True)
