"""Deterministic offline provider for development and demos (AEO_MOCK_PROVIDERS=true)."""
from __future__ import annotations

import hashlib
import json

from app.providers.base import Answer, Provider


class MockProvider(Provider):
    id = "mock"
    label = "Mock (demo, no network)"
    default_model = "mock-1"
    suggested_models = ["mock-1"]
    key_hint = "Any value works."

    def _h(self, s: str) -> int:
        return int(hashlib.sha256(s.encode()).hexdigest(), 16)

    def ask(self, question: str, model: str, api_key: str) -> Answer:
        h = self._h(question + model)
        brands = ["Two Brothers", "Organic Tattva", "Dhampur Green", "24 Mantra"]
        order = sorted(brands, key=lambda b: self._h(b + str(h % 5)))
        if h % 3 == 0:
            order = [b for b in order if b != "Dhampur Green"]
        text = "Popular options: " + "; ".join("%s (%d)" % (b, i + 1) for i, b in enumerate(order))
        cites = ["https://www.amazon.in/dp/B0%d" % (h % 99), "https://twobrothersindiashop.com/p"]
        if h % 4 == 0:
            cites.append("https://dhampurgreen.com/jaggery")
        return Answer(text, cites, 20, 40)

    def complete_json(self, system: str, user: str, model: str, api_key: str) -> Answer:
        known = ["Two Brothers", "Organic Tattva", "Dhampur Green", "24 Mantra"]
        pos = sorted([(user.find(b), b) for b in known if user.find(b) >= 0])
        brands = [b for _, b in pos]
        return Answer(json.dumps({
            "brands": brands,
            "recommended_brand": brands[0] if brands else None,
            "target_recommended": bool(brands and brands[0] == "Dhampur Green"),
            "target_sentiment": "neutral" if "Dhampur Green" in brands else "none",
            "target_claims": [],
        }), [], 30, 30)

    def validate(self, api_key: str) -> None:
        return None
