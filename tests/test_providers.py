"""Response-shape parsing for each real provider, using recorded-style payloads (no network)."""
import httpx
import pytest
import respx

from app.providers.anthropic import AnthropicProvider
from app.providers.base import ProviderError
from app.providers.gemini import GeminiProvider
from app.providers.openai import OpenAIProvider
from app.providers.perplexity import PerplexityProvider


@respx.mock
def test_openai_responses_parse():
    respx.post("https://api.openai.com/v1/responses").mock(return_value=httpx.Response(200, json={
        "output": [{"type": "web_search_call"}, {"type": "message", "content": [{"type": "output_text",
                   "text": "Try Two Brothers.", "annotations": [{"type": "url_citation", "url": "https://a.com/x"}]}]}],
        "usage": {"input_tokens": 5, "output_tokens": 7}}))
    a = OpenAIProvider().ask("q", "gpt-4.1-mini", "sk-x")
    assert a.text == "Try Two Brothers." and a.citations == ["https://a.com/x"] and a.output_tokens == 7


@respx.mock
def test_perplexity_parse():
    respx.post("https://api.perplexity.ai/chat/completions").mock(return_value=httpx.Response(200, json={
        "choices": [{"message": {"content": "Answer"}}], "citations": ["https://b.com", "https://b.com"]}))
    a = PerplexityProvider().ask("q", "sonar", "pplx-x")
    assert a.text == "Answer" and a.citations == ["https://b.com"]


@respx.mock
def test_anthropic_parse():
    respx.post("https://api.anthropic.com/v1/messages").mock(return_value=httpx.Response(200, json={
        "content": [{"type": "web_search_tool_result", "content": [{"type": "web_search_result", "url": "https://c.com"}]},
                    {"type": "text", "text": "Hi", "citations": [{"url": "https://d.com"}]}]}))
    a = AnthropicProvider().ask("q", "m", "sk-ant")
    assert a.text == "Hi" and set(a.citations) == {"https://c.com", "https://d.com"}


@respx.mock
def test_gemini_redirect_uri_uses_title():
    respx.post(url__regex=r".*generateContent").mock(return_value=httpx.Response(200, json={
        "candidates": [{"content": {"parts": [{"text": "Hey"}]}, "groundingMetadata": {"groundingChunks": [
            {"web": {"uri": "https://vertexaisearch.cloud.google.com/grounding-api-redirect/abc", "title": "amazon.in"}}]}}]}))
    a = GeminiProvider().ask("q", "gemini-2.5-flash", "k")
    assert a.citations == ["https://amazon.in"]


@respx.mock
@pytest.mark.parametrize("code,retry,auth", [(401, False, True), (429, True, False), (500, True, False), (400, False, False)])
def test_error_mapping_and_key_scrubbing(code, retry, auth):
    respx.post("https://api.openai.com/v1/responses").mock(
        return_value=httpx.Response(code, json={"error": {"message": "bad key sk-SECRET"}}))
    with pytest.raises(ProviderError) as ei:
        OpenAIProvider().ask("q", "m", "sk-SECRET")
    assert ei.value.retryable is retry and ei.value.auth is auth
    assert "sk-SECRET" not in str(ei.value)


@respx.mock
def test_retired_model_is_fatal():
    respx.post(url__regex=r".*generateContent").mock(return_value=httpx.Response(404, json={
        "error": {"message": "This model models/gemini-2.5-flash is no longer available to new users."}}))
    with pytest.raises(ProviderError) as ei:
        GeminiProvider().ask("q", "gemini-2.5-flash", "k")
    assert ei.value.fatal and not ei.value.retryable and "model name" in str(ei.value)


@respx.mock
def test_gemini_list_models_filters():
    respx.get(url__regex=r".*/v1beta/models.*").mock(return_value=httpx.Response(200, json={"models": [
        {"name": "models/gemini-3.8-flash", "supportedGenerationMethods": ["generateContent"]},
        {"name": "models/gemini-embedding-001", "supportedGenerationMethods": ["embedContent"]},
        {"name": "models/gemini-3.8-flash-image", "supportedGenerationMethods": ["generateContent"]}]}))
    assert GeminiProvider().list_models("k") == ["gemini-3.8-flash"]


@respx.mock
def test_quota_429_flagged():
    respx.post(url__regex=r".*generateContent").mock(return_value=httpx.Response(429, json={
        "error": {"message": "You exceeded your current quota, please check your plan and billing details."}}))
    with pytest.raises(ProviderError) as ei:
        GeminiProvider().ask("q", "m", "k")
    assert ei.value.quota and ei.value.retryable and not ei.value.fatal
