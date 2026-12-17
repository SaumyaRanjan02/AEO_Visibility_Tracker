from __future__ import annotations

from typing import Any, Dict, List

from app.config import get_settings
from app.providers.base import Answer, Provider


def _base() -> str:
    return get_settings().openai_base_url



def _hdr(key: str) -> Dict[str, str]:
    return {"Authorization": "Bearer " + key, "Content-Type": "application/json"}


class OpenAIProvider(Provider):
    id = "openai"
    label = "OpenAI (ChatGPT)"
    default_model = "gpt-4.1-mini"
    suggested_models = ["gpt-4.1-mini", "gpt-4.1", "gpt-4o-mini", "gpt-4o"]
    key_hint = "Starts with sk-. Create at platform.openai.com > API keys (separate from ChatGPT Plus)."

    def ask(self, question: str, model: str, api_key: str) -> Answer:
        data = self._post(_base() + "/responses", api_key,
                          {"model": model, "tools": [{"type": "web_search"}], "input": question},
                          _hdr(api_key))
        text_parts: List[str] = []
        urls: List[str] = []
        for item in data.get("output", []) or []:
            if item.get("type") != "message":
                continue
            for c in item.get("content", []) or []:
                if c.get("type") == "output_text":
                    text_parts.append(c.get("text", ""))
                    for a in c.get("annotations", []) or []:
                        if a.get("type") == "url_citation" and a.get("url"):
                            urls.append(a["url"])
        usage = data.get("usage", {}) or {}
        return Answer("\n".join(text_parts).strip(), _dedupe(urls),
                      usage.get("input_tokens", 0), usage.get("output_tokens", 0))

    def complete_json(self, system: str, user: str, model: str, api_key: str) -> Answer:
        data = self._post(_base() + "/chat/completions", api_key, {
            "model": model, "temperature": 0, "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }, _hdr(api_key))
        text = (((data.get("choices") or [{}])[0]).get("message") or {}).get("content", "") or ""
        u = data.get("usage", {}) or {}
        return Answer(text, [], u.get("prompt_tokens", 0), u.get("completion_tokens", 0))

    def validate(self, api_key: str) -> None:
        self._request("GET", _base() + "/models", api_key, headers=_hdr(api_key))

    def list_models(self, api_key: str) -> List[str]:
        data = self._request("GET", _base() + "/models", api_key, headers=_hdr(api_key))
        ids = [m.get("id", "") for m in data.get("data", []) or []]
        skip = ("audio", "realtime", "tts", "transcribe", "image", "embedding", "moderation", "search-preview")
        return sorted(i for i in ids if i.startswith(("gpt-", "o")) and not any(s in i for s in skip))


def _dedupe(xs: List[Any]) -> List[str]:
    seen, out = set(), []
    for x in xs:
        if x and x not in seen:
            seen.add(x)
            out.append(x)
    return out
