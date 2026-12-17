from __future__ import annotations

from typing import Dict, List

from app.config import get_settings
from app.providers.base import Answer, Provider


def _base() -> str:
    return get_settings().gemini_base_url



def _hdr(key: str) -> Dict[str, str]:
    return {"x-goog-api-key": key, "Content-Type": "application/json"}


class GeminiProvider(Provider):
    id = "gemini"
    label = "Google Gemini"
    default_model = ""  # Google retires models quickly; the UI picks from the live list
    suggested_models: List[str] = []
    key_hint = "Create at aistudio.google.com/apikey."

    def _generate(self, model: str, key: str, body: dict) -> dict:
        return self._post("%s/models/%s:generateContent" % (_base(), model), key, body, _hdr(key))

    def ask(self, question: str, model: str, api_key: str) -> Answer:
        data = self._generate(model, api_key, {"contents": [{"parts": [{"text": question}]}],
                                               "tools": [{"google_search": {}}]})
        cand = (data.get("candidates") or [{}])[0]
        text = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts", []))
        urls: List[str] = []
        for ch in (cand.get("groundingMetadata") or {}).get("groundingChunks", []) or []:
            web = ch.get("web") or {}
            uri, title = web.get("uri", ""), web.get("title", "")
            # Gemini returns opaque redirect URIs; the title carries the real domain.
            if "vertexaisearch.cloud.google.com" in uri and title:
                uri = "https://" + title.strip()
            if uri:
                urls.append(uri)
        u = data.get("usageMetadata", {}) or {}
        return Answer(text.strip(), list(dict.fromkeys(urls)),
                      u.get("promptTokenCount", 0), u.get("candidatesTokenCount", 0))

    def complete_json(self, system: str, user: str, model: str, api_key: str) -> Answer:
        data = self._generate(model, api_key, {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"parts": [{"text": user}]}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json"},
        })
        cand = (data.get("candidates") or [{}])[0]
        text = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts", []))
        u = data.get("usageMetadata", {}) or {}
        return Answer(text, [], u.get("promptTokenCount", 0), u.get("candidatesTokenCount", 0))

    def validate(self, api_key: str) -> None:
        self._request("GET", _base() + "/models", api_key, headers=_hdr(api_key))

    def list_models(self, api_key: str) -> List[str]:
        data = self._request("GET", _base() + "/models?pageSize=1000", api_key, headers=_hdr(api_key))
        out = []
        for m in data.get("models", []) or []:
            name = (m.get("name") or "").replace("models/", "")
            if "gemini" in name and "generateContent" in (m.get("supportedGenerationMethods") or []) \
                    and not any(s in name for s in ("embedding", "image", "tts", "audio", "live", "robotics",
                                                  "transcribe", "banana", "computer-use", "customtools")):
                out.append(name)
        return sorted(out, reverse=True)
