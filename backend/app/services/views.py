"""Conversion des objets en base vers les formes JSON du contrat (vues enrichies)."""

from app.core.config import get_settings
from app.models import Invoice, Transaction
from app.schemas import InvoiceOut, TransactionViewOut
from app.services.access import Access
from app.services.finance import effective_allocations, transaction_reconciliation_status


def transaction_view(access: Access, tx: Transaction) -> TransactionViewOut:
    status = transaction_reconciliation_status(tx.id, access.reconciliations)
    imputations = [
        {
            "entity_id": a.entity_id,
            "cost_center_id": a.cost_center_id,
            "percent_bp": a.percent_bp,
            "amount_cents": a.amount_cents,
            "implicit": a.implicit,
        }
        for a in effective_allocations(tx, access.allocations_by_tx.get(tx.id, []))
    ]
    return TransactionViewOut.model_validate(
        {
            **{k: getattr(tx, k) for k in TransactionViewOut.model_fields if hasattr(tx, k)},
            "imputations": imputations,
            "reconciliation_status": status,
            "missing_receipt": tx.direction == "debit" and status != "matched",
        }
    )


def invoice_out(invoice: Invoice) -> InvoiceOut:
    doc = invoice.document
    source = None
    if doc is not None:
        source = {
            "file_name": doc.file_name,
            "url": f"{get_settings().api_prefix}/invoices/{invoice.id}/document",
            "size_bytes": doc.size_bytes,
            "uploaded_at": doc.uploaded_at,
        }
    data = {k: getattr(invoice, k) for k in InvoiceOut.model_fields if k not in ("lines", "source_document")}
    data["lines"] = list(invoice.lines)
    data["source_document"] = source
    return InvoiceOut.model_validate(data)
