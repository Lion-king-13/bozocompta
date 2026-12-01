"""Point d'entrée UNIQUE vers l'IA. Toute fonctionnalité IA passe par `run_ai`, qui :

1. applique une éventuelle erreur simulée (O5) ;
2. vérifie le quota du palier (O4) ;
3. appelle le modèle (OpenRouter ou mock) ;
4. valide la réponse avec Pydantic (jamais de JSON brut en base) ;
5. journalise tokens, coût, latence et statut dans `ai_usage` — même en cas d'échec.
"""

from typing import TypeVar

from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.deps import RequestContext
from app.models import AIUsage
from app.services.ai.client import (
    AIResult,
    AIServiceError,
    AIUsageInfo,
    ai_invalid_response,
    ai_unavailable,
    get_ai_client,
)
from app.services.ai.usage import ensure_quota, indicative_cost_cents, quota_exceeded_error

M = TypeVar("M", bound=BaseModel)

SIMULABLE_ERRORS = ("ai_timeout", "ai_invalid_json", "ai_quota")
_DROPPED_KEYWORDS = ("title", "default", "minimum", "maximum", "minLength", "maxLength", "minItems", "maxItems")


def _record(
    db: Session,
    ctx: RequestContext,
    feature: str,
    info: AIUsageInfo | AIResult | None,
    status: str,
    error_code: str | None = None,
) -> AIUsage:
    settings = get_settings()
    prompt = info.prompt_tokens if info else 0
    completion = info.completion_tokens if info else 0
    row = AIUsage(
        organization_id=ctx.organization_id,
        user_id=ctx.user_id,
        feature=feature,
        mode=info.mode if info else settings.ai_mode,
        model=info.model if info else settings.openrouter_model,
        input_tokens=prompt,
        output_tokens=completion,
        cost_usd=info.cost_usd if info else 0,
        cost_cents=indicative_cost_cents(prompt + completion) if status == "success" else 0,
        latency_ms=info.latency_ms if info else 0,
        status=status,
        error_code=error_code,
    )
    db.add(row)
    db.commit()  # on garde la trace même si la requête échoue ensuite (seuls les succès comptent dans le quota)
    return row


def _simulate(db: Session, ctx: RequestContext, feature: str, kind: str) -> None:
    if kind == "ai_timeout":
        err = ai_unavailable("erreur simulée : délai dépassé")
    elif kind == "ai_invalid_json":
        err = ai_invalid_response("erreur simulée : JSON non conforme")
    elif kind == "ai_quota":
        err = quota_exceeded_error()
    else:
        return
    _record(db, ctx, feature, None, "simulated_error", err.code)
    err.details = [*err.details, {"field": "simulation", "message": f"Erreur simulée ({kind})."}]
    raise err


def run_ai(
    db: Session,
    ctx: RequestContext,
    *,
    feature: str,
    system: str,
    user: str,
    schema_name: str,
    output_model: type[M],
    simulate: str | None = None,
) -> tuple[M, AIUsage]:
    if simulate and get_settings().error_simulation_enabled and simulate in SIMULABLE_ERRORS:
        _simulate(db, ctx, feature, simulate)

    ensure_quota(db, ctx.organization_id, ctx.plan)

    try:
        result = get_ai_client().complete_json(system=system, user=user, schema_name=schema_name, schema=strict_schema(output_model))
    except AIServiceError as exc:
        _record(db, ctx, feature, exc.usage, "error", exc.code)
        raise

    try:
        parsed = output_model.model_validate(result.data)
    except ValidationError as exc:
        _record(db, ctx, feature, result, "error", "AI_INVALID_RESPONSE")
        raise ai_invalid_response(f"schéma non respecté : {exc.error_count()} erreur(s)") from exc

    usage = _record(db, ctx, feature, result, "success")
    return parsed, usage


def strict_schema(model: type[BaseModel]) -> dict:
    """Convertit un modèle Pydantic en JSON Schema « strict » attendu par OpenRouter/OpenAI :
    tous les champs requis, aucun champ supplémentaire, pas de $ref."""
    schema = model.model_json_schema()
    defs = schema.pop("$defs", {})

    def resolve(node):
        if isinstance(node, dict):
            if "$ref" in node:
                return resolve(defs[node["$ref"].split("/")[-1]])
            # les bornes (minimum, maxLength…) ne sont pas acceptées par tous les fournisseurs en mode strict :
            # on les retire du schéma envoyé, Pydantic les vérifie de toute façon côté serveur.
            node = {k: resolve(v) for k, v in node.items() if k not in _DROPPED_KEYWORDS}
            if node.get("type") == "object" and "properties" in node:
                node["required"] = list(node["properties"].keys())
                node["additionalProperties"] = False
            return node
        if isinstance(node, list):
            return [resolve(v) for v in node]
        return node

    return resolve(schema)
