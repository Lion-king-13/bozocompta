"""Le client OpenRouter réel, testé sans réseau (httpx.post est remplacé)."""

from decimal import Decimal

import httpx
import pytest

from app.core.config import get_settings
from app.services.ai.client import AIServiceError, OpenRouterClient


@pytest.fixture
def live_client(settings):
    settings.openrouter_api_key = "sk-test"
    return OpenRouterClient(get_settings())


def fake_response(status=200, content='{"ok": true}', usage=None):
    body = {"model": "openai/gpt-4o-mini", "choices": [{"message": {"content": content}}], "usage": usage or {}}
    return httpx.Response(status, json=body)


def call(client):
    return client.complete_json(system="s", user="u", schema_name="t", schema={"type": "object"})


def test_cout_et_tokens_lus_dans_usage(live_client, monkeypatch):
    sent = {}

    def fake_post(url, json, headers, timeout):
        sent.update(json)
        return fake_response(usage={"prompt_tokens": 800, "completion_tokens": 150, "cost": 0.000165})

    monkeypatch.setattr(httpx, "post", fake_post)
    result = call(live_client)
    assert result.data == {"ok": True}
    assert (result.prompt_tokens, result.completion_tokens) == (800, 150)
    assert result.cost_usd == Decimal("0.000165")
    assert sent["response_format"]["type"] == "json_schema"
    assert sent["provider"] == {"require_parameters": True}


def test_json_entoure_de_balises_accepte(live_client, monkeypatch):
    monkeypatch.setattr(httpx, "post", lambda *a, **k: fake_response(content='```json\n{"a": 1}\n```'))
    assert call(live_client).data == {"a": 1}


@pytest.mark.parametrize(
    "behaviour, code",
    [
        (lambda *a, **k: (_ for _ in ()).throw(httpx.ReadTimeout("t")), "AI_UNAVAILABLE"),
        (lambda *a, **k: fake_response(status=402), "AI_UNAVAILABLE"),
        (lambda *a, **k: fake_response(status=500), "AI_UNAVAILABLE"),
        (lambda *a, **k: fake_response(content="pas du json"), "AI_INVALID_RESPONSE"),
    ],
)
def test_erreurs_converties(live_client, monkeypatch, behaviour, code):
    monkeypatch.setattr(httpx, "post", behaviour)
    with pytest.raises(AIServiceError) as exc:
        call(live_client)
    assert exc.value.code == code


def test_cle_absente(settings):
    settings.openrouter_api_key = ""
    with pytest.raises(AIServiceError):
        OpenRouterClient(get_settings())
