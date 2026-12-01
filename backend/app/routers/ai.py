import uuid

from fastapi import APIRouter
from sqlalchemy import select

from app.core.config import get_settings
from app.deps import DB, Ctx, SimulatedError, get_owned
from app.models import AIInsight, AIUsage
from app.schemas import AIUsageSummary, InsightOut, InsightsRunOut, InsightStatusIn
from app.services.ai.usage import get_quota_state
from app.services.insights import generate_insights

router = APIRouter(prefix="/ai", tags=["IA"])


@router.get("/usage", response_model=AIUsageSummary, summary="Consommation IA du mois (tokens, coût, quota)")
def usage(db: DB, ctx: Ctx):
    s = get_settings()
    state = get_quota_state(db, ctx.organization_id, ctx.plan)
    recent = db.scalars(select(AIUsage).where(AIUsage.organization_id == ctx.organization_id).order_by(AIUsage.created_at.desc()).limit(20)).all()
    return AIUsageSummary(
        plan=state.plan,
        period_start=state.period_start,
        resets_at=state.resets_at,
        calls_used=state.calls_used,
        calls_limit=state.calls_limit,
        tokens_used=state.tokens_used,
        tokens_limit=state.tokens_limit,
        cost_usd=state.cost_usd,
        ai_mode=s.ai_mode,
        model=s.openrouter_model if s.ai_mode == "live" else "mock/cashlens-demo",
        recent=recent,
    )


@router.post("/insights/generate", response_model=InsightsRunOut, summary="Lancer l'analyse IA des dépenses")
def run_insights(db: DB, ctx: Ctx, simulate: SimulatedError):
    return generate_insights(db, ctx, simulate)


@router.get("/insights", response_model=list[InsightOut])
def list_insights(db: DB, ctx: Ctx, status: str | None = "open"):
    q = select(AIInsight).where(AIInsight.organization_id == ctx.organization_id)
    if status:
        q = q.where(AIInsight.status == status)
    return db.scalars(q.order_by(AIInsight.created_at.desc())).all()


@router.patch("/insights/{insight_id}", response_model=InsightOut)
def update_insight(insight_id: uuid.UUID, body: InsightStatusIn, db: DB, ctx: Ctx):
    insight = get_owned(db, AIInsight, insight_id, ctx, "Conseil")
    insight.status = body.status
    db.commit()
    db.refresh(insight)
    return insight
