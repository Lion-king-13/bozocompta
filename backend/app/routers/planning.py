"""Budgets mensuels, abonnements fournisseurs et échéances."""

import re
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query, Response
from sqlalchemy import select

from app.core import clock
from app.core.errors import NotFound, validation_error
from app.deps import Acc
from app.models import Budget, CostCenter, Invoice, Subscription
from app.schemas import BudgetDetailOut, BudgetIn, BudgetOut, BudgetStatusOut, DueItemOut, SubscriptionOut
from app.services.access import Access
from app.services.finance import budget_lines, compute_budget_status, compute_due_items, compute_imputed_lines
from app.services.money import add_days, month_range

router = APIRouter(tags=["Budgets et abonnements"])

_MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def imputed_lines_for_month(access: Access, month: str):
    """Lignes imputées de TOUTES les transactions (une part imputée à l'entité peut venir d'une transaction
    payée par une autre entité)."""
    start, end = month_range(month)
    holders = {c.id: c.holder_user_id for c in access.cards.values()}
    return compute_imputed_lines(access.transactions, access.allocations_by_tx, holders, start, end)


def _budget(access: Access, budget_id: str) -> Budget:
    budget = access.db.get(Budget, budget_id)
    if budget is None or budget.organization_id != access.org_id or budget.entity_id not in access.entity_ids:
        raise NotFound("Budget")
    return budget


def _check_budget(access: Access, body: BudgetIn) -> dict:
    access.require("budgets:manage")
    access.assert_entity(body.entity_id)
    label = body.label.strip()
    if not label:
        raise validation_error("label", "Le libellé est requis.")
    if not _MONTH.match(body.month):
        raise validation_error("month", "Mois attendu au format AAAA-MM.")
    if body.amount_cents <= 0:
        raise validation_error("amountCents", "Le montant doit être supérieur à zéro.")
    if body.cost_center_id:
        cc = access.db.get(CostCenter, body.cost_center_id)
        if cc is None or cc.entity_id != body.entity_id:
            raise validation_error("costCenterId", "Le centre de coûts doit appartenir à l'entité du budget.")
    return {**body.model_dump(), "label": label}


@router.get("/budgets", response_model=list[BudgetStatusOut])
def list_budgets(
    access: Acc,
    entity_id: Annotated[str | None, Query(alias="entityId")] = None,
    month: Annotated[str | None, Query()] = None,
):
    access.require("budgets:read")
    if entity_id:
        access.assert_entity(entity_id)
    month = month or clock.current_month()
    if not _MONTH.match(month):
        raise validation_error("month", "Mois attendu au format AAAA-MM.")
    lines = imputed_lines_for_month(access, month)
    budgets = access.db.scalars(
        select(Budget).where(Budget.organization_id == access.org_id, Budget.month == month).order_by(Budget.id)
    )
    return [
        compute_budget_status(b, lines)
        for b in budgets
        if b.entity_id in access.entity_ids and (not entity_id or b.entity_id == entity_id)
    ]


@router.get("/budgets/{budget_id}", response_model=BudgetDetailOut)
def get_budget(budget_id: str, access: Acc):
    access.require("budgets:read")
    budget = _budget(access, budget_id)
    lines = imputed_lines_for_month(access, budget.month)
    txs = access.transactions_by_id
    return {
        "status": compute_budget_status(budget, lines),
        "lines": [
            {**ln.__dict__, "label": txs[ln.transaction_id].label, "counterparty_name": txs[ln.transaction_id].counterparty_name}
            for ln in budget_lines(budget, lines)
        ],
    }


@router.post("/budgets", response_model=BudgetOut, status_code=201)
def create_budget(body: BudgetIn, access: Acc):
    budget = Budget(organization_id=access.org_id, **_check_budget(access, body))
    access.db.add(budget)
    access.db.commit()
    return budget


@router.put("/budgets/{budget_id}", response_model=BudgetOut)
def update_budget(budget_id: str, body: BudgetIn, access: Acc):
    data = _check_budget(access, body)
    budget = _budget(access, budget_id)
    for key, value in data.items():
        setattr(budget, key, value)
    access.db.commit()
    return budget


@router.delete("/budgets/{budget_id}", status_code=204)
def delete_budget(budget_id: str, access: Acc):
    access.require("budgets:manage")
    access.db.delete(_budget(access, budget_id))
    access.db.commit()
    return Response(status_code=204)


# ---------- Abonnements et échéances ----------


@router.get("/subscriptions", response_model=list[SubscriptionOut])
def list_subscriptions(access: Acc, entity_id: Annotated[str | None, Query(alias="entityId")] = None):
    access.require("subscriptions:read")
    if entity_id:
        access.assert_entity(entity_id)
    rows = access.db.scalars(select(Subscription).where(Subscription.organization_id == access.org_id).order_by(Subscription.id))
    return [s for s in rows if s.entity_id in access.entity_ids and (not entity_id or s.entity_id == entity_id)]


def due_items(access: Access, start: date, end: date) -> list[dict]:
    subs = list(access.db.scalars(select(Subscription).where(Subscription.organization_id == access.org_id)))
    invoices = list(access.db.scalars(select(Invoice).where(Invoice.organization_id == access.org_id)))
    return compute_due_items(subs, invoices, start, end, clock.today())


@router.get("/due-items", response_model=list[DueItemOut], summary="Échéances : renouvellements et factures à payer")
def list_due_items(
    access: Acc,
    entity_id: Annotated[str | None, Query(alias="entityId")] = None,
    from_: Annotated[date | None, Query(alias="from")] = None,
    to: Annotated[date | None, Query()] = None,
):
    access.require("subscriptions:read")
    if entity_id:
        access.assert_entity(entity_id)
    start = from_ or clock.today()
    end = to or add_days(clock.today(), 30)
    return [
        d
        for d in due_items(access, start, end)
        if d["entity_id"] in access.entity_ids and (not entity_id or d["entity_id"] == entity_id)
    ]
