"""Consommation IA et quota de l'offre (tokens par mois), comme frontend/src/config/plans.ts.

- Seuls les appels RÉUSSIS comptent (un appel en échec ou simulé n'est pas décompté).
- Le coût affiché est INDICATIF (tarif de l'offre) ; le coût réel OpenRouter est conservé à part (cost_usd).
"""

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import clock
from app.core.config import get_settings
from app.core.errors import AppError
from app.models import AIUsage, PlanId
from app.services.money import divide_rounded, month_range, ratio_bp


def included_tokens(plan_id: str) -> int:
    s = get_settings()
    return s.quota_pro_tokens if plan_id == PlanId.PRO else s.quota_essentiel_tokens


def indicative_cost_cents(tokens: int) -> int:
    return divide_rounded(tokens * get_settings().ai_cost_per_million_tokens_cents, 1_000_000)


def usage_records(db: Session, organization_id: str) -> list[AIUsage]:
    """Appels réussis de l'organisation (les seuls qui comptent et qui sont affichés)."""
    return list(
        db.scalars(
            select(AIUsage)
            .where(AIUsage.organization_id == organization_id, AIUsage.status == "success")
            .order_by(AIUsage.created_at.desc(), AIUsage.id)
        )
    )


def record_date(row: AIUsage) -> date:
    return row.created_at.date()


def summarize(records: list[AIUsage], start: date, end: date, included: int) -> dict:
    in_period = [r for r in records if start <= record_date(r) <= end]
    by_feature: dict[str, dict] = {}
    for r in in_period:
        entry = by_feature.setdefault(r.feature, {"feature": r.feature, "tokens": 0, "cost_cents": 0})
        entry["tokens"] += r.input_tokens + r.output_tokens
        entry["cost_cents"] += r.cost_cents
    total = sum(r.input_tokens + r.output_tokens for r in in_period)
    return {
        "period_start": start,
        "period_end": end,
        "total_tokens": total,
        "included_tokens": included,
        "quota_used_bp": ratio_bp(total, included) if included > 0 else 0,
        "quota_exceeded": total >= included,
        "total_cost_cents": sum(r.cost_cents for r in in_period),
        "by_feature": list(by_feature.values()),
    }


def tokens_used_this_month(db: Session, organization_id: str) -> int:
    start, end = month_range(clock.current_month())
    return sum(r.input_tokens + r.output_tokens for r in usage_records(db, organization_id) if start <= record_date(r) <= end)


def quota_exceeded_error() -> AppError:
    return AppError(
        "AI_QUOTA_EXCEEDED",
        "Le quota d'IA de votre offre est atteint pour ce mois. Les fonctions sans IA restent disponibles.",
        429,
    )


def ensure_quota(db: Session, organization_id: str, plan_id: str) -> None:
    if tokens_used_this_month(db, organization_id) >= included_tokens(plan_id):
        raise quota_exceeded_error()
