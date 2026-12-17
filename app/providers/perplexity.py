from __future__ import annotations

from typing import Dict

from app.config import get_settings
from app.providers.base import Answer, Provider


def _url() -> str:
    return get_settings().perplexity_base_url + "/chat/completions"



def _hdr(key: str) -> Dict[str, str]:
    return {"Authorization": "Bearer " + key, "Content-Type": "application/json"}


class PerplexityProvider(Provider):
    id = "perplexity"
    label = "Perplexity"
    default_model = "sonar"
    suggested_models = ["sonar", "sonar-pro"]
    key_hint = "Starts with pplx-. Create at perplexity.ai/settings/api and add credits."
    can_read = False  # search-grounded models are a poor fit for strict extraction

    def ask(self, question: str, model: str, api_key: str) -> Answer:
        data = self._post(_url(), api_key, {"model": model,
                                         "messages": [{"role": "user", "content": question}]},
                          _hdr(api_key))
        text = (((data.get("choices") or [{}])[0]).get("message") or {}).get("content", "") or ""
        cites = data.get("citations") or [r.get("url") for r in (data.get("search_results") or [])]
        cites = [c for c in cites if isinstance(c, str)]
        u = data.get("usage", {}) or {}
        return Answer(text.strip(), list(dict.fromkeys(cites)),
                      u.get("prompt_tokens", 0), u.get("completion_tokens", 0))

    def complete_json(self, system: str, user: str, model: str, api_key: str) -> Answer:
        raise NotImplementedError("perplexity is not used as a reader")

    def validate(self, api_key: str) -> None:
        self._post(_url(), api_key, {"model": self.default_model, "max_tokens": 1,
                                  "messages": [{"role": "user", "content": "ping"}]}, _hdr(api_key))
