"""Synthèse d'un tableau de bord — mêmes calculs et mêmes règles de visibilité que les listes,
pour que les chiffres se recoupent (port de frontend/src/services/dashboard/mockDashboardService.ts)."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import select

from app.core import clock
from app.deps import Acc
from app.models import AIInsight, Budget, Invoice
from app.routers.ai import usage_summary
from app.routers.planning import due_items, imputed_lines_for_month
from app.schemas import DashboardSummaryOut
from app.services.finance import compute_budget_status, compute_imputed_lines, compute_spend_report, transaction_reconciliation_status
from app.services.money import add_days

router = APIRouter(tags=["Tableau de bord"])


@router.get("/dashboard/summary", response_model=DashboardSummaryOut)
def get_summary(
    access: Acc,
    entity_id: Annotated[str | None, Query(alias="entityId")] = None,
    from_: Annotated[date | None, Query(alias="from")] = None,
    to: Annotated[date | None, Query()] = None,
):
    access.require("dashboard:read")
    if entity_id:
        access.assert_entity(entity_id)
    today = clock.today()
    start = from_ or date(today.year, 1, 1)
    end = to or today
    entities = access.entity_ids

    def in_scope(eid: str) -> bool:
        return eid == entity_id if entity_id else eid in entities

    # ---- Dépenses (calcul unique). Dépense d'un porteur hors périmètre : comptée, mais sans carte ni nom.
    visible_tx = access.visible_transactions()
    hidden = {t.id for t in visible_tx if (h := access.card_holder_id(t)) and not access.can_see_holder(h)}
    holders = {c.id: c.holder_user_id for c in access.cards.values()}
    lines = compute_imputed_lines(visible_tx, access.allocations_by_tx, holders, start, end, hidden)
    spend = compute_spend_report(lines, start, end, entity_id, None if access.full_access else set(entities))

    # ---- Compteurs : mêmes règles que les listes
    listed_tx = [t for t in visible_tx if not entity_id or access.tx_concerns_entity(t, entity_id)] if access.can("transactions:read") else []
    missing = [
        t for t in listed_tx if t.direction == "debit" and transaction_reconciliation_status(t.id, access.reconciliations) != "matched"
    ]
    listed_ids = {t.id for t in listed_tx}
    pending = (
        [r for r in access.reconciliations if r.status == "suggested" and r.transaction_id in listed_ids]
        if access.can("reconciliations:read")
        else []
    )
    invoices = (
        [
            i
            for i in access.db.scalars(select(Invoice).where(Invoice.organization_id == access.org_id))
            if access.invoice_visible(i) and (not entity_id or access.invoice_concerns_entity(i, entity_id))
        ]
        if access.can("invoices:read")
        else []
    )
    to_pay = [i for i in invoices if i.status in ("to_review", "approved", "disputed")]

    month = clock.current_month()
    budgets = []
    if access.can("budgets:read"):
        month_lines = imputed_lines_for_month(access, month)
        rows = access.db.scalars(select(Budget).where(Budget.organization_id == access.org_id, Budget.month == month).order_by(Budget.id))
        budgets = [compute_budget_status(b, month_lines) for b in rows if in_scope(b.entity_id)]

    dues = [d for d in due_items(access, today, add_days(today, 30)) if in_scope(d["entity_id"])] if access.can("subscriptions:read") else []

    open_insights = 0
    if access.can("ai-insights:read"):
        rows = access.db.scalars(select(AIInsight).where(AIInsight.organization_id == access.org_id, AIInsight.status == "open"))
        open_insights = sum(1 for i in rows if (not entity_id if i.entity_id is None else in_scope(i.entity_id)))

    return {
        "period": {"start": start, "end": end},
        "entity_id": entity_id,
        "spend": spend,
        "to_pay_invoice_count": len(to_pay),
        "to_pay_cents": sum(i.total_incl_vat_cents for i in to_pay),
        "invoices_to_review_count": sum(1 for i in invoices if i.status == "to_review"),
        "bank_inflows_cents": sum(
            t.amount_cents for t in listed_tx if t.direction == "credit" and in_scope(t.entity_id) and start <= t.booking_date <= end
        ),
        "missing_receipt_count": len(missing),
        "missing_receipt_cents": sum(t.amount_cents for t in missing),
        "pending_reconciliation_count": len(pending),
        "budgets": budgets,
        "upcoming_dues": dues,
        "open_insight_count": open_insights,
        "ai_usage": usage_summary(access, month),
    }
