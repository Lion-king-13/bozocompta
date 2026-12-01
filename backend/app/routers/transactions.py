import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, File, Form, Query, UploadFile
from sqlalchemy import select

from app.deps import DB, Ctx
from app.models import Transaction
from app.schemas import ImportReportOut, TransactionOut
from app.services.importers.transactions_csv import import_transactions_csv

router = APIRouter(prefix="/transactions", tags=["Transactions"])


@router.post("/import", response_model=ImportReportOut, summary="Importer un relevé CSV")
def import_csv(
    db: DB,
    ctx: Ctx,
    file: Annotated[UploadFile, File(description="CSV : date, amount, merchant[, currency, description, card_last4, category]")],
    entity_id: Annotated[uuid.UUID | None, Form(description="Entité par défaut si la carte n'est pas indiquée")] = None,
):
    report = import_transactions_csv(db, ctx, file.file.read(), entity_id)
    return ImportReportOut(**report.__dict__)


@router.get("", response_model=list[TransactionOut])
def list_transactions(
    db: DB,
    ctx: Ctx,
    entity_id: uuid.UUID | None = None,
    card_id: uuid.UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    limit: Annotated[int, Query(le=500)] = 100,
    offset: int = 0,
):
    q = select(Transaction).where(Transaction.organization_id == ctx.organization_id)
    if entity_id:
        q = q.where(Transaction.entity_id == entity_id)
    if card_id:
        q = q.where(Transaction.card_id == card_id)
    if date_from:
        q = q.where(Transaction.booking_date >= date_from)
    if date_to:
        q = q.where(Transaction.booking_date <= date_to)
    return db.scalars(q.order_by(Transaction.booking_date.desc()).limit(limit).offset(offset)).all()
