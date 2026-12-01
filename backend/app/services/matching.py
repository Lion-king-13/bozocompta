"""Rapprochement facture ↔ transaction (déterministe, sans IA : c'est du calcul, donc gratuit et explicable).

Score sur 1 :
- montant identique : 0,5 (écart ≤ 1 % : 0,35)
- date du paiement proche de la date de facture : jusqu'à 0,25
- nom du fournisseur ressemblant au libellé du commerçant : jusqu'à 0,25
Au-dessus de 0,6 → suggestion. Un humain confirme ou rejette.
"""

import re
import unicodedata
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from difflib import SequenceMatcher

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.deps import RequestContext
from app.models import Invoice, InvoiceStatus, Reconciliation, ReconciliationStatus, Transaction

THRESHOLD = 0.6
DATE_WINDOW_DAYS = 30
_LEGAL_FORMS = r"\b(sa|srl|sprl|sas|sarl|bv|nv|gmbh|ltd|inc|sasu|eurl)\b"


def normalize_name(name: str | None) -> str:
    if not name:
        return ""
    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    name = re.sub(_LEGAL_FORMS, " ", name)
    name = re.sub(r"[^a-z0-9]+", " ", name)
    return " ".join(name.split())


def name_similarity(a: str | None, b: str | None) -> float:
    na, nb = normalize_name(a), normalize_name(b)
    if not na or not nb:
        return 0.0
    if na in nb or nb in na:
        return 1.0
    return SequenceMatcher(None, na, nb).ratio()


def score_pair(invoice: Invoice, tx: Transaction) -> tuple[float, list[str]]:
    reasons: list[str] = []
    total = invoice.total_incl_tax
    if total is None or invoice.invoice_date is None or total <= 0:
        return 0.0, reasons
    if invoice.currency != tx.currency:
        return 0.0, reasons

    score = 0.0
    diff = abs(Decimal(tx.amount) - Decimal(total))
    if diff == 0:
        score += 0.5
        reasons.append("Montant identique")
    elif diff / total <= Decimal("0.01"):
        score += 0.35
        reasons.append(f"Montant proche (écart {diff} {tx.currency})")
    else:
        return 0.0, reasons

    days = abs((tx.booking_date - invoice.invoice_date).days)
    if days <= 3:
        score += 0.25
    elif days <= 10:
        score += 0.15
    elif days <= DATE_WINDOW_DAYS:
        score += 0.05
    reasons.append(f"Paiement à {days} jour(s) de la date de facture")

    sim = name_similarity(invoice.supplier_name, tx.merchant)
    if sim >= 0.5:
        score += 0.25 * sim
        reasons.append(f"Fournisseur ressemblant ({round(sim * 100)} %)")

    return round(min(score, 1.0), 3), reasons


def _has_confirmed(db: Session, *, invoice_id=None, transaction_id=None) -> bool:
    q = select(Reconciliation.id).where(Reconciliation.status == ReconciliationStatus.CONFIRMED)
    q = q.where(Reconciliation.invoice_id == invoice_id) if invoice_id else q.where(Reconciliation.transaction_id == transaction_id)
    return db.scalar(q.limit(1)) is not None


def _upsert_suggestion(db: Session, invoice: Invoice, tx: Transaction, score: float, reasons: list[str]) -> Reconciliation | None:
    existing = db.scalar(select(Reconciliation).where(Reconciliation.invoice_id == invoice.id, Reconciliation.transaction_id == tx.id))
    if existing:
        if existing.status == ReconciliationStatus.SUGGESTED:
            existing.score, existing.reasons = score, reasons
        return None
    rec = Reconciliation(
        organization_id=invoice.organization_id,
        invoice_id=invoice.id,
        transaction_id=tx.id,
        status=ReconciliationStatus.SUGGESTED,
        score=score,
        reasons=reasons,
    )
    db.add(rec)
    return rec


def suggest_for_invoice(db: Session, invoice: Invoice) -> list[Reconciliation]:
    if invoice.status == InvoiceStatus.REJECTED or invoice.total_incl_tax is None or invoice.invoice_date is None:
        return []
    if _has_confirmed(db, invoice_id=invoice.id):
        return []
    total = Decimal(invoice.total_incl_tax)
    candidates = db.scalars(
        select(Transaction).where(
            Transaction.organization_id == invoice.organization_id,
            Transaction.amount.between(total * Decimal("0.99"), total * Decimal("1.01")),
            Transaction.booking_date.between(
                invoice.invoice_date - timedelta(days=DATE_WINDOW_DAYS),
                invoice.invoice_date + timedelta(days=DATE_WINDOW_DAYS),
            ),
        )
    ).all()
    created = []
    for tx in candidates:
        if _has_confirmed(db, transaction_id=tx.id):
            continue
        score, reasons = score_pair(invoice, tx)
        if score >= THRESHOLD and (rec := _upsert_suggestion(db, invoice, tx, score, reasons)):
            created.append(rec)
    db.flush()
    return created


def suggest_for_transaction(db: Session, tx: Transaction) -> list[Reconciliation]:
    amount = Decimal(tx.amount)
    invoices = db.scalars(
        select(Invoice).where(
            Invoice.organization_id == tx.organization_id,
            Invoice.status != InvoiceStatus.REJECTED,
            Invoice.total_incl_tax.between(amount * Decimal("0.99"), amount * Decimal("1.01")),
            Invoice.invoice_date.between(tx.booking_date - timedelta(days=DATE_WINDOW_DAYS), tx.booking_date + timedelta(days=DATE_WINDOW_DAYS)),
        )
    ).all()
    created = []
    for inv in invoices:
        if _has_confirmed(db, invoice_id=inv.id):
            continue
        score, reasons = score_pair(inv, tx)
        if score >= THRESHOLD and (rec := _upsert_suggestion(db, inv, tx, score, reasons)):
            created.append(rec)
    db.flush()
    return created


def decide(db: Session, ctx: RequestContext, rec: Reconciliation, confirm: bool) -> Reconciliation:
    if rec.status != ReconciliationStatus.SUGGESTED:
        raise AppError("CONFLICT", "Ce rapprochement a déjà été traité.", 409)
    now = datetime.now(UTC)
    if confirm:
        if _has_confirmed(db, invoice_id=rec.invoice_id) or _has_confirmed(db, transaction_id=rec.transaction_id):
            raise AppError("CONFLICT", "La facture ou le paiement est déjà rapproché.", 409)
        rec.status = ReconciliationStatus.CONFIRMED
        # Les autres suggestions concurrentes deviennent caduques
        others = db.scalars(
            select(Reconciliation).where(
                Reconciliation.id != rec.id,
                Reconciliation.status == ReconciliationStatus.SUGGESTED,
                (Reconciliation.invoice_id == rec.invoice_id) | (Reconciliation.transaction_id == rec.transaction_id),
            )
        ).all()
        for other in others:
            other.status, other.decided_at, other.decided_by_id = ReconciliationStatus.REJECTED, now, ctx.user_id
        # La transaction hérite de la catégorie et de la carte de la facture
        tx, inv = rec.transaction, rec.invoice
        if tx.category_id is None and inv.category_id is not None:
            tx.category_id = inv.category_id
        if inv.paid_with_card_id is None and tx.card_id is not None:
            inv.paid_with_card_id = tx.card_id
    else:
        rec.status = ReconciliationStatus.REJECTED
    rec.decided_at, rec.decided_by_id = now, ctx.user_id
    db.commit()
    db.refresh(rec)
    return rec
