from __future__ import annotations

from typing import Dict, List

from app.config import get_settings
from app.providers.base import Answer, Provider


def _base() -> str:
    return get_settings().anthropic_base_url



def _hdr(key: str) -> Dict[str, str]:
    return {"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"}


class AnthropicProvider(Provider):
    id = "anthropic"
    label = "Anthropic (Claude)"
    default_model = "claude-haiku-5-5"
    suggested_models = ["claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"]
    key_hint = "Starts with sk-ant-. Create at console.anthropic.com. Web search must be enabled for your org."

    def ask(self, question: str, model: str, api_key: str) -> Answer:
        data = self._post(_base() + "/messages", api_key, {
            "model": model, "max_tokens": 1500,
            "tools": [{"type": "web_search_20250305", "name": "web_search", "max_uses": 5}],
            "messages": [{"role": "user", "content": question}],
        }, _hdr(api_key))
        texts: List[str] = []
        urls: List[str] = []
        for block in data.get("content", []) or []:
            t = block.get("type")
            if t == "text":
                texts.append(block.get("text", ""))
                for c in block.get("citations", []) or []:
                    if c.get("url"):
                        urls.append(c["url"])
            elif t == "web_search_tool_result" and isinstance(block.get("content"), list):
                urls.extend(r["url"] for r in block["content"] if isinstance(r, dict) and r.get("url"))
        u = data.get("usage", {}) or {}
        return Answer("".join(texts).strip(), list(dict.fromkeys(urls)),
                      u.get("input_tokens", 0), u.get("output_tokens", 0))

    def complete_json(self, system: str, user: str, model: str, api_key: str) -> Answer:
        data = self._post(_base() + "/messages", api_key, {
            "model": model, "max_tokens": 1500, "temperature": 0, "system": system,
            "messages": [{"role": "user", "content": user}, {"role": "assistant", "content": "{"}],
        }, _hdr(api_key))
        text = "{" + "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        u = data.get("usage", {}) or {}
        return Answer(text, [], u.get("input_tokens", 0), u.get("output_tokens", 0))

    def validate(self, api_key: str) -> None:
        self._request("GET", _base() + "/models", api_key, headers=_hdr(api_key))

    def list_models(self, api_key: str) -> List[str]:
        data = self._request("GET", _base() + "/models?limit=100", api_key, headers=_hdr(api_key))
        return [m["id"] for m in data.get("data", []) or [] if m.get("id")]
