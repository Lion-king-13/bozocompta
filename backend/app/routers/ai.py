"""Analyses IA et consommation IA (tokens, coût indicatif, quota de l'offre)."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import select

from app.core import clock
from app.core.errors import NotFound, conflict, validation_error
from app.deps import Acc, SimulatedError, context_of
from app.models import AIInsight
from app.schemas import AiInsightOut, AiUsageRecordOut, AiUsageSummaryOut, Page, paginate
from app.services.access import Access
from app.services.ai.usage import included_tokens, record_date, summarize, usage_records
from app.services.insights import generate_insights
from app.services.money import month_range

router = APIRouter(prefix="/ai", tags=["IA"])


def _visible_insights(access: Access) -> list[AIInsight]:
    access.require("ai-insights:read")
    rows = access.db.scalars(select(AIInsight).where(AIInsight.organization_id == access.org_id))
    return [i for i in rows if i.entity_id is None or i.entity_id in access.entity_ids]


def _sorted(insights: list[AIInsight]) -> list[AIInsight]:
    return sorted(insights, key=lambda i: (i.created_at.replace(tzinfo=None), i.id), reverse=True)


@router.get("/insights", response_model=list[AiInsightOut], summary="Analyses enregistrées (sans appel IA)")
def list_insights(
    access: Acc,
    type: Annotated[str | None, Query()] = None,
    status: Annotated[str | None, Query()] = None,
    entity_id: Annotated[str | None, Query(alias="entityId")] = None,
):
    if entity_id:
        access.assert_entity(entity_id)
    return _sorted(
        [
            i
            for i in _visible_insights(access)
            if (not type or i.type == type) and (not status or i.status == status) and (not entity_id or i.entity_id == entity_id)
        ]
    )


@router.post("/insights/analyze", response_model=list[AiInsightOut], summary="Lancer l'analyse IA des dépenses")
def analyze(access: Acc, simulate: SimulatedError):
    access.require("ai-insights:read")
    generate_insights(access.db, context_of(access), simulate)
    return _sorted([i for i in _visible_insights(access) if i.status == "open"])


def _decide(access: Access, insight_id: str, status: str) -> AIInsight:
    insight = next((i for i in _visible_insights(access) if i.id == insight_id), None)
    if insight is None:
        raise NotFound("Analyse")
    if insight.status != "open":
        raise conflict("Cette suggestion a déjà été traitée.")
    insight.status = status
    insight.decided_at = clock.now()
    insight.decided_by_user_id = access.user_id
    access.db.commit()
    return insight


@router.post("/insights/{insight_id}/dismiss", response_model=AiInsightOut)
def dismiss(insight_id: str, access: Acc):
    return _decide(access, insight_id, "dismissed")


@router.post("/insights/{insight_id}/resolve", response_model=AiInsightOut)
def resolve(insight_id: str, access: Acc):
    return _decide(access, insight_id, "resolved")


# ---------- Consommation ----------


def usage_summary(access: Access, month: str) -> dict:
    start, end = month_range(month)
    return summarize(usage_records(access.db, access.org_id), start, end, included_tokens(access.plan_id))


@router.get("/usage/summary", response_model=AiUsageSummaryOut, summary="Consommation du mois et quota de l'offre")
def get_usage_summary(access: Acc, month: Annotated[str | None, Query()] = None):
    access.require("ai-usage:read")
    month = month or clock.current_month()
    try:
        return usage_summary(access, month)
    except ValueError as exc:
        raise validation_error("month", "Mois attendu au format AAAA-MM.") from exc


@router.get("/usage", response_model=Page[AiUsageRecordOut], summary="Journal des appels IA réussis")
def list_usage(
    access: Acc,
    from_: Annotated[date | None, Query(alias="from")] = None,
    to: Annotated[date | None, Query()] = None,
    feature: Annotated[str | None, Query()] = None,
    user_id: Annotated[str | None, Query(alias="userId")] = None,
    page: Annotated[int | None, Query()] = None,
    page_size: Annotated[int | None, Query(alias="pageSize")] = None,
):
    access.require("ai-usage:read")
    items = []
    for r in usage_records(access.db, access.org_id):
        day = record_date(r)
        if (from_ and day < from_) or (to and day > to) or (feature and r.feature != feature) or (user_id and r.user_id != user_id):
            continue
        items.append(
            {
                "id": r.id,
                "organization_id": r.organization_id,
                "user_id": r.user_id or "",
                "feature": r.feature,
                "date": day,
                "input_tokens": r.input_tokens,
                "output_tokens": r.output_tokens,
                "cost_cents": r.cost_cents,
            }
        )
    items.sort(key=lambda r: r["id"])
    items.sort(key=lambda r: r["date"], reverse=True)
    return paginate(items, page, page_size)
