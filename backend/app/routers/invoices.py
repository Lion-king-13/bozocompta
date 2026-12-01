"""Factures : liste, détail, saisie manuelle, correction, contestation, validation, import PDF (brouillon IA)."""

from typing import Annotated

from fastapi import APIRouter, File, Query, Response, UploadFile
from sqlalchemy import select

from app.core.errors import NotFound, conflict, validation_error
from app.deps import Acc, SimulatedError, context_of
from app.models import Category, Document, Invoice, InvoiceDraft, InvoiceLine, InvoiceStatus, Supplier
from app.schemas import InvoiceDraftOut, InvoiceIn, InvoiceOut, Page, ReasonIn, paginate
from app.services.access import Access
from app.services.extraction import import_invoice_pdf
from app.services.finance import compute_line
from app.services.views import invoice_out

router = APIRouter(tags=["Factures"])

SORT_KEYS = {"issueDate": "issue_date", "dueDate": "due_date", "number": "number", "totalInclVatCents": "total_incl_vat_cents"}


# ---------- Règles communes ----------


def _check_input(access: Access, body: InvoiceIn) -> None:
    access.assert_entity(body.entity_id)
    supplier = access.db.get(Supplier, body.supplier_id)
    if supplier is None or supplier.organization_id != access.org_id:
        raise validation_error("supplierId", "Fournisseur inconnu.")
    if body.category_id:
        category = access.db.get(Category, body.category_id)
        if category is None or category.organization_id != access.org_id:
            raise validation_error("categoryId", "Catégorie inconnue.")
    if not body.number.strip():
        raise validation_error("number", "Le numéro de facture est requis.")
    if not body.lines:
        raise validation_error("lines", "Au moins une ligne est requise.")
    for i, line in enumerate(body.lines):
        if not line.description.strip():
            raise validation_error(f"lines.{i}.description", "La description est requise.")
        if line.quantity <= 0:
            raise validation_error(f"lines.{i}.quantity", "Quantité entière positive requise.")
        if line.unit_price_cents < 0:
            raise validation_error(f"lines.{i}.unitPriceCents", "Prix unitaire invalide (centimes, positif).")
        if not 0 <= line.vat_rate_bp <= 10_000:
            raise validation_error(f"lines.{i}.vatRateBp", "Taux de TVA invalide (0 à 100 %).")
    if body.due_date < body.issue_date:
        raise validation_error("dueDate", "L'échéance doit suivre la date d'émission.")


def _assert_not_duplicate(access: Access, body: InvoiceIn, allow_duplicate: bool, except_id: str | None = None) -> None:
    """Même fournisseur + même numéro (casse ignorée) qu'une facture non annulée → 409, sauf confirmation explicite."""
    if allow_duplicate:
        return
    number = body.number.strip().lower()
    candidates = access.db.scalars(
        select(Invoice).where(
            Invoice.organization_id == access.org_id,
            Invoice.supplier_id == body.supplier_id,
            Invoice.status != InvoiceStatus.CANCELLED,
        )
    )
    for existing in candidates:
        if existing.id != except_id and existing.number.strip().lower() == number:
            raise conflict(
                f"Doublon potentiel : une facture {existing.number} de ce fournisseur existe déjà.",
                [{"field": "number", "message": f"Doublon de la facture {existing.id}."}],
            )


def _apply_input(invoice: Invoice, body: InvoiceIn, provenance: str) -> None:
    """Les totaux sont TOUJOURS recalculés par le serveur à partir des lignes (TVA arrondie par ligne)."""
    lines = []
    for i, ln in enumerate(body.lines):
        totals = compute_line(ln.quantity, ln.unit_price_cents, ln.vat_rate_bp)
        lines.append(
            InvoiceLine(
                position=i,
                description=ln.description.strip(),
                quantity=ln.quantity,
                unit_price_cents=ln.unit_price_cents,
                vat_rate_bp=ln.vat_rate_bp,
                provenance=provenance,
                **totals,
            )
        )
    invoice.entity_id = body.entity_id
    invoice.supplier_id = body.supplier_id
    invoice.category_id = body.category_id or None
    invoice.number = body.number.strip()
    invoice.issue_date = body.issue_date
    invoice.due_date = body.due_date
    invoice.lines = lines
    invoice.total_excl_vat_cents = sum(ln.total_excl_vat_cents for ln in lines)
    invoice.vat_cents = sum(ln.vat_cents for ln in lines)
    invoice.total_incl_vat_cents = sum(ln.total_incl_vat_cents for ln in lines)
    invoice.provenance = provenance


def _new_invoice(access: Access, body: InvoiceIn, provenance: str, document_id: str | None = None) -> Invoice:
    invoice = Invoice(organization_id=access.org_id, status=InvoiceStatus.APPROVED, currency="EUR", document_id=document_id)
    _apply_input(invoice, body, provenance)
    access.db.add(invoice)
    access.db.commit()
    access.db.refresh(invoice)
    return invoice


AllowDuplicate = Annotated[bool, Query(alias="allowDuplicate")]


# ---------- Routes ----------


@router.get("/invoices", response_model=Page[InvoiceOut])
def list_invoices(
    access: Acc,
    entity_id: Annotated[str | None, Query(alias="entityId")] = None,
    supplier_id: Annotated[str | None, Query(alias="supplierId")] = None,
    category_id: Annotated[str | None, Query(alias="categoryId")] = None,
    status: Annotated[str | None, Query()] = None,
    search: Annotated[str | None, Query()] = None,
    issued_from: Annotated[str | None, Query(alias="issuedFrom")] = None,
    issued_to: Annotated[str | None, Query(alias="issuedTo")] = None,
    sort_by: Annotated[str | None, Query(alias="sortBy")] = None,
    sort_direction: Annotated[str | None, Query(alias="sortDirection")] = None,
    page: Annotated[int | None, Query()] = None,
    page_size: Annotated[int | None, Query(alias="pageSize")] = None,
):
    access.require("invoices:read")
    if entity_id:
        access.assert_entity(entity_id)
    suppliers = {s.id: s.name for s in access.db.scalars(select(Supplier).where(Supplier.organization_id == access.org_id))}
    needle = (search or "").lower()
    rows = [
        i
        for i in access.db.scalars(select(Invoice).where(Invoice.organization_id == access.org_id))
        if access.invoice_visible(i)
        and (not entity_id or access.invoice_concerns_entity(i, entity_id))
        and (not supplier_id or i.supplier_id == supplier_id)
        and (not category_id or i.category_id == category_id)
        and (not status or i.status == status)
        and (not issued_from or i.issue_date.isoformat() >= issued_from)
        and (not issued_to or i.issue_date.isoformat() <= issued_to)
        and (not needle or any(needle in (h or "").lower() for h in (i.id, i.number, suppliers.get(i.supplier_id))))
    ]
    key = SORT_KEYS.get(sort_by or "issueDate", "issue_date")
    descending = (sort_direction or ("asc" if sort_by else "desc")) == "desc"
    rows.sort(key=lambda i: i.id)  # départage stable : identifiant croissant
    rows.sort(key=lambda i: getattr(i, key), reverse=descending)
    result = paginate(rows, page, page_size)
    result["items"] = [invoice_out(i) for i in result["items"]]
    return result


@router.get("/invoices/{invoice_id}", response_model=InvoiceOut)
def get_invoice(invoice_id: str, access: Acc):
    return invoice_out(access.get_invoice(invoice_id))


@router.get("/invoices/{invoice_id}/document", summary="PDF source de la facture (authentifié)")
def get_invoice_document(invoice_id: str, access: Acc):
    invoice = access.get_invoice(invoice_id)
    doc = access.db.get(Document, invoice.document_id) if invoice.document_id else None
    if doc is None or doc.content is None:
        raise NotFound("Document")
    return Response(
        content=doc.content,
        media_type=doc.content_type,
        headers={"Content-Disposition": f'inline; filename="{doc.file_name}"'},
    )


@router.post("/invoices", response_model=InvoiceOut, status_code=201, summary="Saisie manuelle (sans IA ni quota)")
def create_invoice(body: InvoiceIn, access: Acc, allow_duplicate: AllowDuplicate = False):
    access.require("invoices:write")
    _check_input(access, body)
    _assert_not_duplicate(access, body, allow_duplicate)
    return invoice_out(_new_invoice(access, body, "validated"))


@router.put("/invoices/{invoice_id}", response_model=InvoiceOut, summary="Correction humaine (totaux recalculés)")
def update_invoice(invoice_id: str, body: InvoiceIn, access: Acc, allow_duplicate: AllowDuplicate = False):
    invoice = access.get_invoice(invoice_id)
    access.require("invoices:write")
    if invoice.status in (InvoiceStatus.PAID, InvoiceStatus.CANCELLED) or access.confirmed_tx_of(invoice.id):
        raise conflict("Cette facture est payée, annulée ou rapprochée : elle ne peut plus être modifiée.")
    _check_input(access, body)
    _assert_not_duplicate(access, body, allow_duplicate, except_id=invoice.id)
    _apply_input(invoice, body, "user_corrected")
    access.db.commit()
    access.db.refresh(invoice)
    return invoice_out(invoice)


@router.post("/invoices/{invoice_id}/reject", response_model=InvoiceOut, summary="Contester une facture")
def reject_invoice(invoice_id: str, access: Acc, body: ReasonIn | None = None):
    invoice = access.get_invoice(invoice_id)
    access.require("invoices:write")
    if invoice.status in (InvoiceStatus.PAID, InvoiceStatus.CANCELLED):
        raise conflict("Une facture payée ou annulée ne peut pas être contestée.")
    invoice.status = InvoiceStatus.DISPUTED
    invoice.dispute_reason = ((body.reason if body else None) or "").strip() or None
    access.db.commit()
    return invoice_out(invoice)


@router.post("/invoices/{invoice_id}/validate", response_model=InvoiceOut, summary="Valider une facture relue")
def validate_invoice(invoice_id: str, access: Acc):
    invoice = access.get_invoice(invoice_id)
    access.require("invoices:write")
    if invoice.status in (InvoiceStatus.CANCELLED, InvoiceStatus.PAID):
        raise validation_error("status", "Cette facture ne peut plus être validée.")
    invoice.status = InvoiceStatus.APPROVED
    invoice.provenance = "recorded"
    for line in invoice.lines:
        line.provenance = "recorded"
    access.db.commit()
    return invoice_out(invoice)


@router.post("/invoices/import-pdf", response_model=InvoiceDraftOut, summary="Importer un PDF → brouillon extrait par l'IA")
def import_pdf(access: Acc, simulate: SimulatedError, file: Annotated[UploadFile, File(description="Facture PDF textuelle (≤ 5 Mo)")]):
    access.require("invoices:import")
    content = file.file.read()  # route synchrone : exécutée dans un thread, l'appel IA ne bloque pas le serveur
    draft = import_invoice_pdf(access.db, context_of(access), file_name=file.filename or "facture.pdf", content=content, simulate=simulate)
    return draft.payload


@router.post("/invoice-drafts/{draft_id}/confirm", response_model=InvoiceOut, summary="Enregistrer le brouillon relu")
def confirm_draft(draft_id: str, body: InvoiceIn, access: Acc, allow_duplicate: AllowDuplicate = False):
    access.require("invoices:import")
    draft = access.db.get(InvoiceDraft, draft_id)
    if draft is None or draft.organization_id != access.org_id:
        raise NotFound("Brouillon")
    _check_input(access, body)
    _assert_not_duplicate(access, body, allow_duplicate)
    invoice = _new_invoice(access, body, "recorded", document_id=draft.document_id)
    access.db.delete(draft)
    access.db.commit()
    access.db.refresh(invoice)
    return invoice_out(invoice)
