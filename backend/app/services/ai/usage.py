"""Suivi des coûts/tokens et quotas IA par organisation (O4)."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError
from app.models import AIUsage, Plan

COUNTED_STATUSES = ("success", "error")  # les erreurs simulées et les refus de quota ne comptent pas


@dataclass
class QuotaState:
    plan: str
    calls_used: int
    calls_limit: int
    tokens_used: int
    tokens_limit: int
    cost_usd: Decimal
    period_start: datetime
    resets_at: datetime

    @property
    def exceeded(self) -> bool:
        return self.calls_used >= self.calls_limit or self.tokens_used >= self.tokens_limit


def _month_bounds(now: datetime) -> tuple[datetime, datetime]:
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    end = start.replace(year=start.year + 1, month=1) if start.month == 12 else start.replace(month=start.month + 1)
    return start, end


def plan_limits(plan: str) -> tuple[int, int]:
    s = get_settings()
    if plan == Plan.PRO:
        return s.quota_pro_calls, s.quota_pro_tokens
    return s.quota_free_calls, s.quota_free_tokens


def get_quota_state(db: Session, organization_id: uuid.UUID, plan: str) -> QuotaState:
    start, end = _month_bounds(datetime.now(UTC))
    calls, tokens, cost = db.execute(
        select(
            func.count(AIUsage.id),
            func.coalesce(func.sum(AIUsage.total_tokens), 0),
            func.coalesce(func.sum(AIUsage.cost_usd), 0),
        ).where(
            AIUsage.organization_id == organization_id,
            AIUsage.created_at >= start,
            AIUsage.status.in_(COUNTED_STATUSES),
        )
    ).one()
    calls_limit, tokens_limit = plan_limits(plan)
    return QuotaState(
        plan=plan,
        calls_used=int(calls),
        calls_limit=calls_limit,
        tokens_used=int(tokens),
        tokens_limit=tokens_limit,
        cost_usd=Decimal(str(cost)),
        period_start=start,
        resets_at=end,
    )


def quota_exceeded_error(state: QuotaState) -> AppError:
    return AppError(
        "AI_QUOTA_EXCEEDED",
        "Le quota d'IA de votre palier est atteint pour ce mois. Passez au palier Pro ou attendez le "
        f"{state.resets_at:%d/%m/%Y}. Les fonctions sans IA restent disponibles.",
        429,
        {
            "plan": state.plan,
            "calls_used": state.calls_used,
            "calls_limit": state.calls_limit,
            "tokens_used": state.tokens_used,
            "tokens_limit": state.tokens_limit,
            "resets_at": state.resets_at.isoformat(),
        },
    )


def ensure_quota(db: Session, organization_id: uuid.UUID, plan: str) -> None:
    state = get_quota_state(db, organization_id, plan)
    if state.exceeded:
        raise quota_exceeded_error(state)
