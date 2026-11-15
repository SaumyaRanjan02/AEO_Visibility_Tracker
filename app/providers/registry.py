from __future__ import annotations

from typing import Dict, List

from app.config import get_settings
from app.providers.anthropic import AnthropicProvider
from app.providers.base import Provider
from app.providers.gemini import GeminiProvider
from app.providers.mock import MockProvider
from app.providers.openai import OpenAIProvider
from app.providers.perplexity import PerplexityProvider


def _all() -> Dict[str, Provider]:
    ps: List[Provider] = [OpenAIProvider(), PerplexityProvider(), AnthropicProvider(), GeminiProvider()]
    if get_settings().mock_providers:
        ps.append(MockProvider())
    return {p.id: p for p in ps}


def get_provider(pid: str) -> Provider:
    try:
        return _all()[pid]
    except KeyError:
        raise KeyError("unknown provider: %s" % pid)


def list_providers() -> List[Provider]:
    return list(_all().values())
