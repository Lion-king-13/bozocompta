"""Import d'un relevé de transactions CSV (fictif).

Colonnes attendues (en-tête obligatoire, séparateur ; ou ,) :
    date, amount, merchant            ← obligatoires
    currency, description, card_last4, category   ← facultatives
Dates AAAA-MM-JJ ou JJ/MM/AAAA. Montants « 12.50 » ou « 12,50 ». Un montant positif est une dépense.
"""

import csv
import hashlib
import io
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.deps import RequestContext
from app.models import Card, Category, Entity, Transaction
from app.services.matching import suggest_for_transaction

REQUIRED = ("date", "amount", "merchant")
MAX_ROWS = 5000


@dataclass
class ImportReport:
    imported: int = 0
    duplicates: int = 0
    suggestions_created: int = 0
    errors: list[dict] = field(default_factory=list)


def _parse_date(raw: str) -> date:
    raw = raw.strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"date invalide « {raw} »")


def _parse_amount(raw: str) -> Decimal:
    cleaned = raw.strip().replace(" ", "").replace(" ", "").replace("€", "")
    if "," in cleaned and "." in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    else:
        cleaned = cleaned.replace(",", ".")
    try:
        value = Decimal(cleaned).quantize(Decimal("0.01"))
    except InvalidOperation:
        raise ValueError(f"montant invalide « {raw} »") from None
    if value == 0:
        raise ValueError("montant nul")
    return abs(value)  # certaines banques exportent les dépenses en négatif


def import_transactions_csv(db: Session, ctx: RequestContext, content: bytes, default_entity_id: uuid.UUID | None) -> ImportReport:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("latin-1")
    if not text.strip():
        raise AppError("INVALID_FILE", "Le fichier CSV est vide.", 422)

    try:
        dialect = csv.Sniffer().sniff(text.splitlines()[0], delimiters=";,")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    headers = [h.strip().lower() for h in (reader.fieldnames or [])]
    missing = [c for c in REQUIRED if c not in headers]
    if missing:
        raise AppError("INVALID_FILE", f"Colonnes manquantes : {', '.join(missing)}.", 422, {"expected": list(REQUIRED)})

    if default_entity_id:
        ent = db.get(Entity, default_entity_id)
        if ent is None or ent.organization_id != ctx.organization_id:
            raise AppError("NOT_FOUND", "Entité introuvable.", 404)

    cards = {c.last4: c for c in db.scalars(select(Card).where(Card.organization_id == ctx.organization_id))}
    categories = {c.name.lower(): c.id for c in db.scalars(select(Category).where(Category.organization_id == ctx.organization_id))}

    report = ImportReport()
    new_txs: list[Transaction] = []
    seen_keys: set[str] = set()
    for line_no, raw_row in enumerate(reader, start=2):
        if line_no - 1 > MAX_ROWS:
            report.errors.append({"line": line_no, "message": f"Limite de {MAX_ROWS} lignes atteinte."})
            break
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in raw_row.items()}
        try:
            booking_date = _parse_date(row["date"])
            amount = _parse_amount(row["amount"])
            merchant = row["merchant"]
            if not merchant:
                raise ValueError("commerçant manquant")
            currency = (row.get("currency") or "EUR").upper()[:3]
            card = cards.get(row.get("card_last4", ""))
            if row.get("card_last4") and card is None:
                raise ValueError(f"carte ****{row['card_last4']} inconnue")
            entity_id = card.entity_id if card else default_entity_id
            if entity_id is None:
                raise ValueError("ni carte connue ni entité par défaut")
        except ValueError as exc:
            report.errors.append({"line": line_no, "message": str(exc)})
            continue

        key_src = f"{booking_date}|{amount}|{merchant.lower()}|{row.get('card_last4', '')}|{row.get('description', '')}"
        dedupe_key = hashlib.sha256(key_src.encode()).hexdigest()
        if dedupe_key in seen_keys or db.scalar(
            select(Transaction.id).where(Transaction.organization_id == ctx.organization_id, Transaction.dedupe_key == dedupe_key)
        ):
            report.duplicates += 1
            continue
        seen_keys.add(dedupe_key)

        tx = Transaction(
            organization_id=ctx.organization_id,
            entity_id=entity_id,
            card_id=card.id if card else None,
            category_id=categories.get((row.get("category") or "").lower()),
            booking_date=booking_date,
            amount=amount,
            currency=currency,
            merchant=merchant[:200],
            description=(row.get("description") or None) and row["description"][:500],
            dedupe_key=dedupe_key,
        )
        db.add(tx)
        new_txs.append(tx)

    db.flush()
    for tx in new_txs:
        report.suggestions_created += len(suggest_for_transaction(db, tx))
    report.imported = len(new_txs)
    db.commit()
    return report
