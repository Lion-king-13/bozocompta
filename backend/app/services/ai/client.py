"""Clients IA : OpenRouter (réel) et Mock (gratuit, pour développer sans consommer le crédit de 1 €).

Les deux exposent la même méthode `complete_json`, qui renvoie un dict JSON conforme au schéma demandé.
"""

import json
import re
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Protocol

import httpx

from app.core.config import Settings, get_settings
from app.core.errors import AppError


@dataclass
class AIResult:
    data: dict[str, Any]
    model: str
    mode: str  # live | mock
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: Decimal = Decimal("0")
    latency_ms: int = 0


@dataclass
class AIUsageInfo:
    """Consommation connue même quand l'appel échoue (ex. JSON invalide : les tokens sont quand même payés)."""

    model: str
    mode: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: Decimal = Decimal("0")
    latency_ms: int = 0


class AIServiceError(AppError):
    def __init__(self, code: str, message: str, status_code: int, usage: AIUsageInfo | None = None, details=None):
        super().__init__(code, message, status_code, details)
        self.usage = usage


def ai_unavailable(reason: str, usage: AIUsageInfo | None = None) -> AIServiceError:
    return AIServiceError(
        "AI_UNAVAILABLE",
        "Le service d'IA ne répond pas pour le moment. Réessayez dans quelques instants ; vous pouvez aussi saisir la facture manuellement.",
        503,
        usage,
        [{"field": "ai", "message": reason}],
    )


def ai_invalid_response(reason: str, usage: AIUsageInfo | None = None) -> AIServiceError:
    # Même code que l'indisponibilité pour le frontend (il ne connaît que AI_UNAVAILABLE) ;
    # la raison précise reste dans le message et dans le journal ai_usage.
    return AIServiceError(
        "AI_UNAVAILABLE",
        "L'IA a renvoyé une réponse inexploitable. Rien n'a été enregistré ; réessayez ou saisissez les données.",
        503,
        usage,
        [{"field": "ai", "message": reason}],
    )


class AIClient(Protocol):
    def complete_json(self, *, system: str, user: str, schema_name: str, schema: dict) -> AIResult: ...


def _strip_fences(text: str) -> str:
    text = text.strip()
    match = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.S)
    return match.group(1) if match else text


class OpenRouterClient:
    def __init__(self, settings: Settings):
        if not settings.openrouter_api_key:
            raise ai_unavailable("OPENROUTER_API_KEY manquante")
        self.settings = settings

    def complete_json(self, *, system: str, user: str, schema_name: str, schema: dict) -> AIResult:
        s = self.settings
        payload = {
            "model": s.openrouter_model,
            "temperature": 0,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": schema_name, "strict": True, "schema": schema},
            },
            # n'envoie la requête qu'à un fournisseur qui respecte vraiment le schéma JSON
            "provider": {"require_parameters": True},
        }
        headers = {
            "Authorization": f"Bearer {s.openrouter_api_key}",
            "X-Title": "CashLens",
        }
        start = time.perf_counter()
        try:
            resp = httpx.post(f"{s.openrouter_base_url}/chat/completions", json=payload, headers=headers, timeout=s.ai_timeout_seconds)
        except httpx.TimeoutException as exc:
            raise ai_unavailable("timeout") from exc
        except httpx.HTTPError as exc:
            raise ai_unavailable(f"réseau : {exc.__class__.__name__}") from exc
        latency = int((time.perf_counter() - start) * 1000)

        if resp.status_code == 402:
            raise ai_unavailable("crédit OpenRouter épuisé")
        if resp.status_code >= 400:
            raise ai_unavailable(f"OpenRouter HTTP {resp.status_code}")

        body = resp.json()
        usage = body.get("usage") or {}
        info = AIUsageInfo(
            model=body.get("model", s.openrouter_model),
            mode="live",
            prompt_tokens=int(usage.get("prompt_tokens", 0)),
            completion_tokens=int(usage.get("completion_tokens", 0)),
            # OpenRouter renvoie le coût réel de chaque appel dans usage.cost (en crédits ≈ USD)
            cost_usd=Decimal(str(usage.get("cost", 0) or 0)),
            latency_ms=latency,
        )
        try:
            content = body["choices"][0]["message"]["content"]
            data = json.loads(_strip_fences(content))
            if not isinstance(data, dict):
                raise ValueError("pas un objet JSON")
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise ai_invalid_response(f"JSON illisible : {exc}", info) from exc

        return AIResult(data=data, **info.__dict__)


@dataclass
class MockAIClient:
    """IA simulée : réponses déterministes construites à partir du texte, sans appel réseau ni coût.
    Fonctionne parfaitement sur les PDF de démo de `samples/`."""

    model: str = "mock/cashlens-demo"
    handlers: dict = field(default_factory=dict)

    def complete_json(self, *, system: str, user: str, schema_name: str, schema: dict) -> AIResult:
        from app.services.ai import mock_responses

        start = time.perf_counter()
        handler = getattr(mock_responses, schema_name, None)
        if handler is None:
            raise ai_invalid_response(f"pas de réponse simulée pour {schema_name}")
        data = handler(user)
        return AIResult(
            data=data,
            model=self.model,
            mode="mock",
            prompt_tokens=(len(system) + len(user)) // 4,  # estimation grossière : ~4 caractères par token
            completion_tokens=len(json.dumps(data)) // 4,
            cost_usd=Decimal("0"),
            latency_ms=int((time.perf_counter() - start) * 1000),
        )


def get_ai_client() -> AIClient:
    settings = get_settings()
    if settings.ai_mode == "live":
        return OpenRouterClient(settings)
    return MockAIClient()
