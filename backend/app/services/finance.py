"""CALCUL UNIQUE des dépenses, budgets, échéances et suggestions — port fidèle de frontend/src/domain/finance.

Règles (docs/partie-b/DECISIONS.md) :
1. Unité de dépense = la TRANSACTION de débit. Une facture n'ajoute jamais rien ; un rapprochement n'est qu'un lien.
2. Deux lectures jamais mélangées : « payé par » (entité de la transaction) et « imputé à » (allocations ;
   à défaut 100 % à l'entité payeuse).
3. Invariant : Σ imputé par entité = Σ payé par entité = total organisation.
"""

import re
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date

from app.models import Allocation, Budget, Invoice, Reconciliation, Subscription, Transaction
from app.services.money import (
    FULL_PERCENT_BP,
    add_months,
    allocate_by_percentages,
    apply_rate,
    divide_rounded,
    format_cents,
    ratio_bp,
)

# ---------- Factures ----------


def compute_line(quantity: int, unit_price_cents: int, vat_rate_bp: int) -> dict:
    """HT / TVA / TTC d'une ligne ; TVA arrondie au centime PAR LIGNE."""
    excl = unit_price_cents * quantity
    vat = apply_rate(excl, vat_rate_bp)
    return {"total_excl_vat_cents": excl, "vat_cents": vat, "total_incl_vat_cents": excl + vat}


# ---------- Allocations ----------


@dataclass
class EffectiveAllocation:
    entity_id: str
    cost_center_id: str | None
    percent_bp: int
    amount_cents: int
    implicit: bool


def validate_allocation_inputs(inputs: list[dict]) -> str | None:
    """Message d'erreur si la répartition est invalide, sinon None (mêmes messages que le frontend)."""
    if not inputs:
        return "Au moins une ligne de répartition est requise."
    if any(not i["entity_id"] for i in inputs):
        return "Chaque ligne doit viser une entité."
    if any(not isinstance(i["percent_bp"], int) or i["percent_bp"] <= 0 for i in inputs):
        return "Chaque pourcentage doit être un nombre strictement positif."
    targets = [f"{i['entity_id']}|{i.get('cost_center_id') or ''}" for i in inputs]
    if len(set(targets)) != len(targets):
        return "Une même cible (entité et centre de coûts) apparaît deux fois : regroupez ces lignes."
    total = sum(i["percent_bp"] for i in inputs)
    if total != FULL_PERCENT_BP:
        return f"La répartition doit totaliser exactement 100 % (actuellement {_percent(total)} %)."
    return None


def _percent(bp: int) -> str:
    text = f"{bp / 100:.2f}".rstrip("0").rstrip(".")
    return text


def build_allocation_amounts(amount_cents: int, inputs: list[dict]) -> list[int]:
    """Montants dérivés des pourcentages, au plus grand reste (somme exacte)."""
    return allocate_by_percentages(amount_cents, [i["percent_bp"] for i in inputs])


def effective_allocations(tx: Transaction, explicit: list[Allocation]) -> list[EffectiveAllocation]:
    if explicit:
        return [EffectiveAllocation(a.entity_id, a.cost_center_id, a.percent_bp, a.amount_cents, False) for a in explicit]
    return [EffectiveAllocation(tx.entity_id, None, FULL_PERCENT_BP, tx.amount_cents, True)]


# ---------- Dépenses ----------


@dataclass
class ImputedLine:
    transaction_id: str
    booking_date: date
    paying_entity_id: str
    entity_id: str
    cost_center_id: str | None
    category_id: str | None
    card_id: str | None
    user_id: str | None
    amount_cents: int
    implicit: bool


def compute_imputed_lines(
    transactions: Iterable[Transaction],
    allocations_by_tx: dict[str, list[Allocation]],
    holder_by_card: dict[str, str],
    start: date,
    end: date,
    hidden_card_tx: set[str] | None = None,
) -> list[ImputedLine]:
    """Lignes imputées des transactions de DÉBIT de la période (bornes incluses).
    `hidden_card_tx` : transactions dont la carte et le porteur doivent rester anonymes."""
    lines: list[ImputedLine] = []
    for tx in transactions:
        if tx.direction != "debit" or tx.booking_date < start or tx.booking_date > end:
            continue
        card_id = None if hidden_card_tx and tx.id in hidden_card_tx else tx.card_id
        for a in effective_allocations(tx, allocations_by_tx.get(tx.id, [])):
            lines.append(
                ImputedLine(
                    transaction_id=tx.id,
                    booking_date=tx.booking_date,
                    paying_entity_id=tx.entity_id,
                    entity_id=a.entity_id,
                    cost_center_id=a.cost_center_id,
                    category_id=tx.category_id,
                    card_id=card_id,
                    user_id=holder_by_card.get(card_id) if card_id else None,
                    amount_cents=a.amount_cents,
                    implicit=a.implicit,
                )
            )
    return lines


def _breakdown(lines: list[ImputedLine], key: Callable[[ImputedLine], str | None]) -> list[dict]:
    totals: dict[str | None, int] = {}
    for line in lines:
        k = key(line)
        totals[k] = totals.get(k, 0) + line.amount_cents
    items = [{"key": k, "amount_cents": v} for k, v in totals.items()]
    items.sort(key=lambda i: (-i["amount_cents"], str(i["key"]) if i["key"] is not None else "null"))
    return items


def compute_spend_report(
    all_lines: list[ImputedLine],
    start: date,
    end: date,
    entity_id: str | None = None,
    restrict_to: set[str] | None = None,
) -> dict:
    """Rapport de dépenses d'un périmètre. `restrict_to` : utilisateur limité à certaines entités
    (seules les parts imputées à ces entités comptent)."""
    imputed_scope = [ln for ln in all_lines if ln.entity_id in restrict_to] if restrict_to is not None else all_lines
    paid_scope = [ln for ln in all_lines if ln.paying_entity_id in restrict_to] if restrict_to is not None else all_lines
    imputed = [ln for ln in imputed_scope if ln.entity_id == entity_id] if entity_id else imputed_scope
    paid = [ln for ln in paid_scope if ln.paying_entity_id == entity_id] if entity_id else paid_scope
    by_month = _breakdown(imputed, lambda ln: ln.booking_date.strftime("%Y-%m"))
    by_month.sort(key=lambda i: str(i["key"]))
    return {
        "period": {"start": start, "end": end},
        "entity_id": entity_id,
        "imputed_total_cents": sum(ln.amount_cents for ln in imputed),
        "paid_total_cents": sum(ln.amount_cents for ln in paid),
        "transaction_count": len({ln.transaction_id for ln in imputed}),
        "imputed_by_entity": _breakdown(imputed, lambda ln: ln.entity_id),
        "paid_by_entity": _breakdown(paid, lambda ln: ln.paying_entity_id),
        "by_cost_center": _breakdown(imputed, lambda ln: ln.cost_center_id),
        "by_category": _breakdown(imputed, lambda ln: ln.category_id),
        "by_user": _breakdown(imputed, lambda ln: ln.user_id),
        "by_card": _breakdown(imputed, lambda ln: ln.card_id),
        "by_month": by_month,
    }


# ---------- Budgets ----------


def budget_lines(budget: Budget, lines: list[ImputedLine]) -> list[ImputedLine]:
    return [
        ln
        for ln in lines
        if ln.booking_date.strftime("%Y-%m") == budget.month
        and ln.entity_id == budget.entity_id
        and (not budget.category_id or ln.category_id == budget.category_id)
        and (not budget.cost_center_id or ln.cost_center_id == budget.cost_center_id)
    ]


def compute_budget_status(budget: Budget, lines: list[ImputedLine]) -> dict:
    consumed = sum(ln.amount_cents for ln in budget_lines(budget, lines))
    return {
        "budget": budget,
        "consumed_cents": consumed,
        "remaining_cents": budget.amount_cents - consumed,
        "consumed_bp": ratio_bp(consumed, budget.amount_cents),
        "over_budget": consumed > budget.amount_cents,
    }


# ---------- Abonnements et échéances ----------

_MONTHS = {"monthly": 1, "quarterly": 3, "yearly": 12}


def compute_due_items(subscriptions: list[Subscription], invoices: list[Invoice], start: date, end: date, today: date) -> list[dict]:
    """Renouvellements d'abonnements actifs et dates limites des factures non payées (retards inclus)."""
    items: list[dict] = []
    for sub in subscriptions:
        if sub.status != "active":
            continue
        step = 0
        while True:
            due = add_months(sub.next_renewal_date, _MONTHS[sub.frequency] * step)
            if due > end:
                break
            if due >= start:
                items.append(
                    {
                        "kind": "subscription_renewal",
                        "source_id": sub.id,
                        "entity_id": sub.entity_id,
                        "label": sub.name,
                        "due_date": due,
                        "amount_cents": sub.amount_cents,
                        "overdue": False,
                    }
                )
            step += 1
    for inv in invoices:
        if inv.status not in ("to_review", "approved", "disputed") or inv.due_date > end:
            continue
        overdue = inv.due_date < today
        if inv.due_date < start and not overdue:
            continue
        items.append(
            {
                "kind": "invoice_due",
                "source_id": inv.id,
                "entity_id": inv.entity_id,
                "label": f"Facture {inv.number}",
                "due_date": inv.due_date,
                "amount_cents": inv.total_incl_vat_cents,
                "overdue": overdue,
            }
        )
    items.sort(key=lambda d: (d["due_date"], d["source_id"]))
    return items


def monthly_equivalent_cents(amount_cents: int, frequency: str) -> int:
    return divide_rounded(amount_cents, _MONTHS[frequency])


# ---------- Rapprochements ----------


def transaction_reconciliation_status(transaction_id: str, reconciliations: list[Reconciliation]) -> str:
    related = [r for r in reconciliations if r.transaction_id == transaction_id]
    if any(r.status == "confirmed" for r in related):
        return "matched"
    if any(r.status == "suggested" for r in related):
        return "suggested"
    return "unmatched"


SMALL_GAP_RATIO_PERCENT = 1


def _normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFD", text.lower()))


@dataclass
class MatchCandidate:
    invoice_id: str
    transaction_id: str
    score_bp: int
    reasons: list[str]
    amount_difference_cents: int


def suggest_matches(
    invoices: list[Invoice],
    transactions: list[Transaction],
    reconciliations: list[Reconciliation],
    supplier_names: dict[str, str],
) -> list[MatchCandidate]:
    """Règle simple et explicable (D6 révisé) :
    - montant identique : +60 % ; OU écart ≤ 1 % du TTC avec fournisseur reconnu : +40 % (écart signalé) ;
    - date proche (≤ 7 jours de l'émission ou de l'échéance) : +20 % ;
    - fournisseur reconnu (contrepartie) ou numéro de facture dans le libellé : +20 %.
    1 facture ↔ 1 transaction : on ignore ce qui est déjà lié et les paires déjà rejetées."""
    active = [r for r in reconciliations if r.status != "rejected"]
    linked_inv = {r.invoice_id for r in active}
    linked_tx = {r.transaction_id for r in active}
    rejected = {(r.invoice_id, r.transaction_id) for r in reconciliations if r.status == "rejected"}
    candidates: list[MatchCandidate] = []
    for inv in invoices:
        if inv.status in ("cancelled", "paid") or inv.id in linked_inv:
            continue
        supplier = _normalize(supplier_names.get(inv.supplier_id, ""))
        for tx in transactions:
            if tx.direction != "debit" or tx.id in linked_tx or (inv.id, tx.id) in rejected:
                continue
            diff = tx.amount_cents - inv.total_incl_vat_cents
            supplier_match = (bool(supplier) and _normalize(tx.counterparty_name) == supplier) or (
                _normalize(inv.number) in _normalize(tx.label)
            )
            small_gap = diff != 0 and supplier_match and abs(diff) * 100 <= inv.total_incl_vat_cents * SMALL_GAP_RATIO_PERCENT
            if diff != 0 and not small_gap:
                continue
            reasons = ["Montant identique"] if diff == 0 else []
            score = 6000 if diff == 0 else 4000
            days = min(abs((tx.booking_date - inv.issue_date).days), abs((tx.booking_date - inv.due_date).days))
            if days <= 7:
                score += 2000
                reasons.append("Date proche")
            if supplier_match:
                score += 2000
                reasons.append("Fournisseur reconnu")
            if diff != 0:
                reasons.append(f"Écart de montant de {format_cents(abs(diff))}")
            candidates.append(MatchCandidate(inv.id, tx.id, score, reasons, diff))
    candidates.sort(key=lambda c: (-c.score_bp, c.invoice_id, c.transaction_id))
    used_inv: set[str] = set()
    used_tx: set[str] = set()
    result = []
    for c in candidates:
        if c.invoice_id in used_inv or c.transaction_id in used_tx:
            continue
        used_inv.add(c.invoice_id)
        used_tx.add(c.transaction_id)
        result.append(c)
    return result
