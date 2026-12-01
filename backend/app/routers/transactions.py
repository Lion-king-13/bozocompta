"""Transactions bancaires, comptes, imports CSV, allocations (ventilation d'une transaction)."""

from typing import Annotated

from fastapi import APIRouter, File, Form, Query, UploadFile
from sqlalchemy import select

from app.core import clock
from app.core.errors import NotFound, conflict, validation_error
from app.deps import Acc
from app.models import Allocation, BankAccount, Category, CostCenter, ImportBatch, Transaction
from app.schemas import (
    AllocationOut,
    AllocationsIn,
    BankAccountOut,
    CsvImportResultOut,
    CsvPreviewOut,
    ImportBatchOut,
    Page,
    TransactionPatchIn,
    TransactionViewOut,
    paginate,
)
from app.services.access import Access
from app.services.finance import build_allocation_amounts, validate_allocation_inputs
from app.services.importers.transactions_csv import ParsedRow, check_csv, duplicate_key
from app.services.views import transaction_view

router = APIRouter(tags=["Transactions"])


def _visible_views(access: Access, entity_id: str | None) -> list[TransactionViewOut]:
    access.require("transactions:read")
    if entity_id:
        access.assert_entity(entity_id)
    txs = [t for t in access.visible_transactions() if not entity_id or access.tx_concerns_entity(t, entity_id)]
    txs.sort(key=lambda t: t.id)
    txs.sort(key=lambda t: t.booking_date, reverse=True)
    return [transaction_view(access, t) for t in txs]


@router.get("/transactions", response_model=Page[TransactionViewOut])
def list_transactions(
    access: Acc,
    entity_id: Annotated[str | None, Query(alias="entityId")] = None,
    bank_account_id: Annotated[str | None, Query(alias="bankAccountId")] = None,
    card_id: Annotated[str | None, Query(alias="cardId")] = None,
    category_id: Annotated[str | None, Query(alias="categoryId")] = None,
    holder_user_id: Annotated[str | None, Query(alias="holderUserId")] = None,
    direction: Annotated[str | None, Query()] = None,
    reconciliation_status: Annotated[str | None, Query(alias="reconciliationStatus")] = None,
    missing_receipt: Annotated[bool | None, Query(alias="missingReceipt")] = None,
    search: Annotated[str | None, Query()] = None,
    booked_from: Annotated[str | None, Query(alias="bookedFrom")] = None,
    booked_to: Annotated[str | None, Query(alias="bookedTo")] = None,
    page: Annotated[int | None, Query()] = None,
    page_size: Annotated[int | None, Query(alias="pageSize")] = None,
):
    needle = (search or "").lower()
    items = [
        t
        for t in _visible_views(access, entity_id)
        if (not bank_account_id or t.bank_account_id == bank_account_id)
        and (not card_id or t.card_id == card_id)
        and (not category_id or t.category_id == category_id)
        and (not holder_user_id or (t.card_id and access.cards.get(t.card_id) and access.cards[t.card_id].holder_user_id == holder_user_id))
        and (not direction or t.direction == direction)
        and (not reconciliation_status or t.reconciliation_status == reconciliation_status)
        and (missing_receipt is None or t.missing_receipt == missing_receipt)
        and (not booked_from or t.booking_date.isoformat() >= booked_from)
        and (not booked_to or t.booking_date.isoformat() <= booked_to)
        and (not needle or any(needle in h.lower() for h in (t.id, t.label, t.counterparty_name)))
    ]
    return paginate(items, page, page_size)


@router.get("/transactions/missing-receipts", response_model=list[TransactionViewOut], summary="Débits sans facture rapprochée")
def list_missing_receipts(access: Acc, entity_id: Annotated[str | None, Query(alias="entityId")] = None):
    return [t for t in _visible_views(access, entity_id) if t.missing_receipt]


@router.get("/transactions/{transaction_id}", response_model=TransactionViewOut)
def get_transaction(transaction_id: str, access: Acc):
    access.require("transactions:read")
    return transaction_view(access, access.get_transaction(transaction_id))


@router.patch("/transactions/{transaction_id}", response_model=TransactionViewOut, summary="Corriger la catégorie")
def update_transaction_category(transaction_id: str, body: TransactionPatchIn, access: Acc):
    access.require("transactions:write")
    tx = access.get_transaction(transaction_id)
    if body.category_id:
        category = access.db.get(Category, body.category_id)
        if category is None or category.organization_id != access.org_id:
            raise validation_error("categoryId", "Catégorie inconnue.")
    tx.category_id = body.category_id or None
    tx.category_provenance = "user_corrected" if body.category_id else None
    access.db.commit()
    return transaction_view(access, tx)


@router.get("/bank-accounts", response_model=list[BankAccountOut])
def list_bank_accounts(access: Acc):
    rows = access.db.scalars(select(BankAccount).where(BankAccount.organization_id == access.org_id).order_by(BankAccount.id))
    return [a for a in rows if a.entity_id in access.entity_ids]


@router.get("/import-batches", response_model=list[ImportBatchOut])
def list_import_batches(access: Acc):
    rows = access.db.scalars(
        select(ImportBatch).where(ImportBatch.organization_id == access.org_id).order_by(ImportBatch.imported_at, ImportBatch.id)
    )
    return [b for b in rows if b.entity_id in access.entity_ids]


# ---------- Import CSV ----------


def _existing_keys(access: Access, account_id: str) -> set[str]:
    return {
        duplicate_key(account_id, t.booking_date, t.amount_cents, t.direction, t.label)
        for t in access.transactions
        if t.bank_account_id == account_id
    }


def _preview_row(r: ParsedRow, duplicate: bool) -> dict:
    return {
        "line": r.line,
        "booking_date": r.date,
        "label": r.label,
        "counterparty_name": r.counterparty,
        "amount_cents": r.amount_cents,
        "direction": r.direction,
        "category_code": r.category_code,
        "duplicate": duplicate,
    }


def _account(access: Access, bank_account_id: str) -> BankAccount:
    account = access.db.get(BankAccount, bank_account_id)
    if account is None or account.organization_id != access.org_id:
        raise NotFound("Compte bancaire")
    access.assert_entity(account.entity_id)
    return account


@router.post("/transactions/import-csv", response_model=CsvImportResultOut, status_code=201, summary="Importer un relevé CSV")
def import_csv(
    access: Acc,
    bank_account_id: Annotated[str, Form(alias="bankAccountId")],
    file: Annotated[UploadFile, File(description="CSV ; date;libelle;contrepartie;montant;sens[;categorie]")],
):
    access.require("transactions:import")
    account = _account(access, bank_account_id)
    parsed = check_csv(file.filename or "", file.content_type, file.file.read())
    known = _existing_keys(access, account.id)

    def is_duplicate(r: ParsedRow) -> bool:
        return duplicate_key(account.id, r.date, r.amount_cents, r.direction, r.label) in known

    rows = [r for r in parsed if not is_duplicate(r)]
    skipped = [_preview_row(r, True) for r in parsed if is_duplicate(r)]
    if not rows:
        raise conflict("Toutes les lignes de ce fichier sont déjà importées sur ce compte : rien à importer.")

    db = access.db
    batch = ImportBatch(
        organization_id=access.org_id,
        entity_id=account.entity_id,
        bank_account_id=account.id,
        file_name=(file.filename or "releve.csv")[:255],
        imported_at=clock.now(),
        imported_by_user_id=access.user_id,
        row_count=len(rows),
    )
    db.add(batch)
    db.flush()
    category_by_code = {c.code: c.id for c in db.scalars(select(Category).where(Category.organization_id == access.org_id))}
    created = []
    for r in rows:
        category_id = category_by_code.get(r.category_code) if r.category_code else None
        tx = Transaction(
            organization_id=access.org_id,
            entity_id=account.entity_id,
            bank_account_id=account.id,
            booking_date=r.date,
            label=r.label,
            counterparty_name=r.counterparty,
            amount_cents=r.amount_cents,
            direction=r.direction,
            currency="EUR",
            source="csv_import",
            card_id=None,
            category_id=category_id,
            category_provenance="recorded" if category_id else None,
            import_batch_id=batch.id,
        )
        db.add(tx)
        created.append(tx)
    db.commit()
    return {"batch": batch, "transactions": created, "skipped_duplicates": skipped}


@router.post("/transactions/import-csv/preview", response_model=CsvPreviewOut, summary="Aperçu d'un CSV (rien n'est enregistré)")
def preview_csv(
    access: Acc,
    file: Annotated[UploadFile, File()],
    bank_account_id: Annotated[str | None, Form(alias="bankAccountId")] = None,
):
    access.require("transactions:import")
    rows = check_csv(file.filename or "", file.content_type, file.file.read())
    known: set[str] = set()
    if bank_account_id:
        known = _existing_keys(access, _account(access, bank_account_id).id)
    return {
        "file_name": file.filename or "",
        "rows": [
            _preview_row(r, bool(bank_account_id) and duplicate_key(bank_account_id, r.date, r.amount_cents, r.direction, r.label) in known)
            for r in rows
        ],
    }


# ---------- Allocations ----------


@router.get("/allocations", response_model=list[AllocationOut], tags=["Allocations"], summary="Allocations explicites")
def list_allocations(
    access: Acc,
    transaction_id: Annotated[str | None, Query(alias="transactionId")] = None,
    entity_id: Annotated[str | None, Query(alias="entityId")] = None,
):
    access.require("allocations:read")
    if entity_id:
        access.assert_entity(entity_id)
    visible = {t.id for t in access.visible_transactions()}
    return [
        a
        for tx_id, allocations in sorted(access.allocations_by_tx.items())
        if tx_id in visible and (not transaction_id or tx_id == transaction_id)
        for a in allocations
        if not entity_id or a.entity_id == entity_id
    ]


@router.put(
    "/transactions/{transaction_id}/allocations",
    response_model=list[AllocationOut],
    tags=["Allocations"],
    summary="Ventiler une transaction (somme = 100 % ; liste vide = 100 % à l'entité payeuse)",
)
def replace_allocations(transaction_id: str, body: AllocationsIn, access: Acc):
    access.require("allocations:write")
    tx = access.get_transaction(transaction_id)
    if tx.direction != "debit":
        raise validation_error("transactionId", "Seuls les débits peuvent être ventilés.")
    inputs = [i.model_dump() for i in body.allocations]
    if inputs:
        error = validate_allocation_inputs(inputs)
        if error:
            raise validation_error("allocations", error)
        for i, item in enumerate(inputs):
            access.assert_entity(item["entity_id"])
            if item["cost_center_id"]:
                cc = access.db.get(CostCenter, item["cost_center_id"])
                if cc is None or cc.entity_id != item["entity_id"]:
                    raise validation_error(f"allocations.{i}.costCenterId", "Le centre de coûts doit appartenir à l'entité choisie.")
    db = access.db
    for old in access.allocations_by_tx.get(tx.id, []):
        db.delete(old)
    db.flush()
    created = []
    if inputs:
        for i, (item, amount) in enumerate(zip(inputs, build_allocation_amounts(tx.amount_cents, inputs), strict=True)):
            allocation = Allocation(
                organization_id=access.org_id,
                transaction_id=tx.id,
                position=i,
                entity_id=item["entity_id"],
                cost_center_id=item["cost_center_id"] or None,
                percent_bp=item["percent_bp"],
                amount_cents=amount,
            )
            db.add(allocation)
            created.append(allocation)
    db.commit()
    return created
