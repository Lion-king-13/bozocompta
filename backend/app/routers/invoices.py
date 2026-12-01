import uuid
from typing import Annotated

from fastapi import APIRouter, File, Form, Query, UploadFile
from sqlalchemy import select

from app.core.errors import AppError
from app.deps import DB, Ctx, SimulatedError, get_owned
from app.models import Category, Invoice, InvoiceStatus, Reconciliation
from app.schemas import (
    AllocationOut,
    AllocationsIn,
    InvoiceOut,
    InvoiceSummary,
    ReconciliationOut,
    ValidateIn,
)
from app.services.allocation import set_allocations
from app.services.extraction import import_invoice_pdf, validate_invoice

router = APIRouter(prefix="/invoices", tags=["Factures"])


@router.post("/upload", response_model=InvoiceOut, status_code=201, summary="Importer un PDF (extraction IA)")
def upload_invoice(
    db: DB,
    ctx: Ctx,
    simulate: SimulatedError,
    entity_id: Annotated[uuid.UUID, Form()],
    file: Annotated[UploadFile, File(description="Facture PDF textuelle")],
):
    content = file.file.read()  # route synchrone : FastAPI l'exécute dans un thread, l'appel IA ne bloque pas le serveur
    return import_invoice_pdf(db, ctx, entity_id=entity_id, file_name=file.filename or "facture.pdf", content=content, simulate=simulate)


@router.get("", response_model=list[InvoiceSummary])
def list_invoices(
    db: DB,
    ctx: Ctx,
    status: str | None = None,
    entity_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(le=200)] = 50,
    offset: int = 0,
):
    q = select(Invoice).where(Invoice.organization_id == ctx.organization_id)
    if status:
        q = q.where(Invoice.status == status)
    if entity_id:
        q = q.where(Invoice.entity_id == entity_id)
    q = q.order_by(Invoice.invoice_date.desc().nulls_last(), Invoice.created_at.desc()).limit(limit).offset(offset)
    return db.scalars(q).all()


@router.get("/{invoice_id}", response_model=InvoiceOut)
def get_invoice(invoice_id: uuid.UUID, db: DB, ctx: Ctx):
    return get_owned(db, Invoice, invoice_id, ctx, "Facture")


@router.post("/{invoice_id}/validate", response_model=InvoiceOut, summary="Contrôle humain : valider (et corriger)")
def validate(invoice_id: uuid.UUID, body: ValidateIn, db: DB, ctx: Ctx):
    invoice = get_owned(db, Invoice, invoice_id, ctx, "Facture")
    corrected = None
    if body.corrections:
        c = body.corrections
        category_name = None
        if c.category_id:
            cat = get_owned(db, Category, c.category_id, ctx, "Catégorie")
            category_name = cat.name
        corrected = {
            "supplier_name": c.supplier_name,
            "invoice_number": c.invoice_number,
            "invoice_date": c.invoice_date.isoformat() if c.invoice_date else None,
            "due_date": c.due_date.isoformat() if c.due_date else None,
            "currency": c.currency,
            "category": category_name,
            "lines": [
                {
                    "description": ln.description,
                    "quantity": float(ln.quantity),
                    "unit_price": float(ln.unit_price),
                    "amount": None,
                    "tax_rate": float(ln.tax_rate) if ln.tax_rate is not None else None,
                }
                for ln in c.lines
            ],
            "total_excl_tax": float(c.total_excl_tax) if c.total_excl_tax is not None else None,
            "total_tax": float(c.total_tax) if c.total_tax is not None else None,
            "total_incl_tax": float(c.total_incl_tax) if c.total_incl_tax is not None else None,
        }
    return validate_invoice(db, ctx, invoice, corrected)


@router.post("/{invoice_id}/reject", response_model=InvoiceOut)
def reject(invoice_id: uuid.UUID, db: DB, ctx: Ctx):
    invoice = get_owned(db, Invoice, invoice_id, ctx, "Facture")
    if invoice.status == InvoiceStatus.VALIDATED:
        raise AppError("CONFLICT", "Une facture validée ne peut plus être rejetée.", 409)
    invoice.status = InvoiceStatus.REJECTED
    invoice.allocations = []
    db.commit()
    db.refresh(invoice)
    return invoice


@router.delete("/{invoice_id}", status_code=204, summary="Supprimer définitivement (RGPD)")
def delete_invoice(invoice_id: uuid.UUID, db: DB, ctx: Ctx):
    invoice = get_owned(db, Invoice, invoice_id, ctx, "Facture")
    db.delete(invoice)
    db.commit()


@router.get("/{invoice_id}/allocations", response_model=list[AllocationOut])
def get_allocations(invoice_id: uuid.UUID, db: DB, ctx: Ctx):
    return get_owned(db, Invoice, invoice_id, ctx, "Facture").allocations


@router.put("/{invoice_id}/allocations", response_model=list[AllocationOut], summary="Répartir la facture (somme = 100 %)")
def put_allocations(invoice_id: uuid.UUID, body: AllocationsIn, db: DB, ctx: Ctx):
    invoice = get_owned(db, Invoice, invoice_id, ctx, "Facture")
    return set_allocations(db, ctx, invoice, [i.model_dump() for i in body.items])


@router.get("/{invoice_id}/reconciliations", response_model=list[ReconciliationOut])
def invoice_reconciliations(invoice_id: uuid.UUID, db: DB, ctx: Ctx):
    get_owned(db, Invoice, invoice_id, ctx, "Facture")
    return db.scalars(select(Reconciliation).where(Reconciliation.invoice_id == invoice_id).order_by(Reconciliation.score.desc())).all()
