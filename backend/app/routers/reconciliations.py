"""Rapprochements facture ↔ transaction. Une suggestion ne devient définitive qu'après décision humaine."""

from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import select

from app.core import clock
from app.core.errors import NotFound, conflict, validation_error
from app.deps import Acc
from app.models import Invoice, Reconciliation, Supplier
from app.schemas import ManualReconciliationIn, ReasonIn, ReconciliationOut
from app.services.access import Access
from app.services.finance import suggest_matches

router = APIRouter(prefix="/reconciliations", tags=["Rapprochements"])


def _visible(access: Access) -> list[Reconciliation]:
    access.require("reconciliations:read")
    return [r for r in access.reconciliations if (tx := access.transactions_by_id.get(r.transaction_id)) and access.tx_visible(tx)]


def _assert_free(access: Access, invoice_id: str, transaction_id: str, except_id: str | None = None) -> None:
    """1 ↔ 1 : ni la facture ni la transaction ne doivent déjà avoir un rapprochement confirmé."""
    for r in access.reconciliations:
        if r.id != except_id and r.status == "confirmed" and (r.invoice_id == invoice_id or r.transaction_id == transaction_id):
            raise conflict("Cette facture ou cette transaction est déjà rapprochée.")


def _assert_reconcilable(access: Access, invoice: Invoice | None, transaction_id: str) -> None:
    """Seule une facture VALIDÉE peut être rapprochée, et seulement avec un débit (D20, QA-30, QA-31)."""
    tx = access.transactions_by_id.get(transaction_id)
    if tx is not None and tx.direction != "debit":
        raise validation_error("transactionId", "Seul un paiement (débit) peut être rapproché d’une facture.")
    if invoice is not None and invoice.status != "approved":
        raise conflict(
            "Cette facture est déjà payée."
            if invoice.status == "paid"
            else "Validez d’abord la facture : seule une facture validée peut être rapprochée."
        )


def _mark_paid(access: Access, invoice: Invoice, transaction_id: str) -> None:
    """Le paiement confirmé fait passer la facture à « payée » (date = date de la transaction)."""
    tx = access.transactions_by_id.get(transaction_id)
    if tx is None:
        raise NotFound("Transaction")
    if invoice.status == "cancelled":
        raise conflict("Cette facture est annulée.")
    invoice.status = "paid"
    invoice.paid_at = tx.booking_date


@router.get("", response_model=list[ReconciliationOut])
def list_reconciliations(
    access: Acc,
    status: Annotated[str | None, Query()] = None,
    entity_id: Annotated[str | None, Query(alias="entityId")] = None,
):
    access.require("reconciliations:read")
    if entity_id:
        access.assert_entity(entity_id)
    return [
        r
        for r in _visible(access)
        if (not status or r.status == status)
        and (not entity_id or access.tx_concerns_entity(access.transactions_by_id[r.transaction_id], entity_id))
    ]


@router.post("/suggest", response_model=list[ReconciliationOut], summary="Calculer de nouvelles suggestions")
def suggest(access: Acc):
    access.require("reconciliations:read")
    db = access.db
    invoices = [i for i in db.scalars(select(Invoice).where(Invoice.organization_id == access.org_id)) if access.invoice_visible(i)]
    names = {s.id: s.name for s in db.scalars(select(Supplier).where(Supplier.organization_id == access.org_id))}
    now = clock.now()
    created = []
    for c in suggest_matches(invoices, access.visible_transactions(), access.reconciliations, names):
        rec = Reconciliation(
            organization_id=access.org_id,
            invoice_id=c.invoice_id,
            transaction_id=c.transaction_id,
            status="suggested",
            origin="ai_suggestion",
            confidence_bp=c.score_bp,
            match_reasons=c.reasons,
            amount_difference_cents=c.amount_difference_cents,
            suggested_at=now,
        )
        db.add(rec)
        created.append(rec)
    db.commit()
    return created


def _decide(access: Access, rec_id: str, status: str, reason: str | None = None) -> Reconciliation:
    access.require("reconciliations:validate")
    rec = next((r for r in _visible(access) if r.id == rec_id), None)
    if rec is None:
        raise NotFound("Rapprochement")
    if rec.status != "suggested":
        raise conflict("Ce rapprochement a déjà été traité.")
    if status == "confirmed":
        invoice = access.db.get(Invoice, rec.invoice_id)
        if invoice is None:
            raise NotFound("Facture")
        _assert_reconcilable(access, invoice, rec.transaction_id)
        _assert_free(access, rec.invoice_id, rec.transaction_id, except_id=rec.id)
        _mark_paid(access, invoice, rec.transaction_id)
    rec.status = status
    rec.decided_at = clock.now()
    rec.decided_by_user_id = access.user_id
    rec.rejection_reason = (reason or "").strip() or None if status == "rejected" else None
    access.db.commit()
    return rec


@router.post("/{rec_id}/confirm", response_model=ReconciliationOut, summary="Confirmer (la facture passe à « payée »)")
def confirm(rec_id: str, access: Acc):
    return _decide(access, rec_id, "confirmed")


@router.post("/{rec_id}/reject", response_model=ReconciliationOut, summary="Rejeter (aucun effet sur la facture)")
def reject(rec_id: str, access: Acc, body: ReasonIn | None = None):
    return _decide(access, rec_id, "rejected", body.reason if body else None)


@router.post("", response_model=ReconciliationOut, status_code=201, summary="Rapprochement manuel (confirmé)")
def create_manual(body: ManualReconciliationIn, access: Acc):
    access.require("reconciliations:validate")
    invoice = access.db.get(Invoice, body.invoice_id)
    if invoice is None or not access.invoice_visible(invoice):
        raise NotFound("Facture")
    tx = access.transactions_by_id.get(body.transaction_id)
    if tx is None or not access.tx_visible(tx):
        raise NotFound("Transaction")
    _assert_reconcilable(access, invoice, tx.id)
    _assert_free(access, invoice.id, tx.id)
    _mark_paid(access, invoice, tx.id)
    now = clock.now()
    rec = Reconciliation(
        organization_id=access.org_id,
        invoice_id=invoice.id,
        transaction_id=tx.id,
        status="confirmed",
        origin="manual",
        confidence_bp=None,
        match_reasons=["Rapprochement manuel"],
        amount_difference_cents=tx.amount_cents - invoice.total_incl_vat_cents,
        suggested_at=now,
        decided_at=now,
        decided_by_user_id=access.user_id,
    )
    access.db.add(rec)
    access.db.commit()
    return rec
