"""Import d'une facture PDF : texte → IA → vérifications serveur → enregistrement (statut « à valider »).

Principe clé du projet : l'IA PROPOSE, le serveur VÉRIFIE et CALCULE, l'humain VALIDE.
"""

import hashlib
import io
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from pydantic import BaseModel, Field
from pypdf import PdfReader
from pypdf.errors import PdfReadError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError
from app.deps import RequestContext
from app.models import Category, Entity, Invoice, InvoiceLine, InvoiceStatus
from app.services.ai.gateway import run_ai
from app.services.ai.prompts import EXTRACTION_SYSTEM, extraction_user_prompt

CENT = Decimal("0.01")
TOLERANCE = Decimal("0.02")


# ---------- Ce que l'IA doit renvoyer (validé par Pydantic) ----------


class ExtractedLine(BaseModel):
    description: str
    quantity: float | None
    unit_price: float | None
    amount: float | None
    tax_rate: float | None


class ExtractedInvoice(BaseModel):
    supplier_name: str | None
    invoice_number: str | None
    invoice_date: str | None
    due_date: str | None
    currency: str | None
    lines: list[ExtractedLine]
    total_excl_tax: float | None
    total_tax: float | None
    total_incl_tax: float | None
    category: str | None
    confidence: float = Field(ge=0, le=1)


# ---------- Vérifications et calculs côté serveur ----------


@dataclass
class CheckedLine:
    description: str
    quantity: Decimal
    unit_price: Decimal
    amount: Decimal
    tax_rate: Decimal | None


@dataclass
class CheckedInvoice:
    supplier_name: str | None
    invoice_number: str | None
    invoice_date: date | None
    due_date: date | None
    currency: str
    lines: list[CheckedLine]
    total_excl_tax: Decimal | None
    total_tax: Decimal | None
    total_incl_tax: Decimal | None
    category_name: str | None
    warnings: list[dict] = field(default_factory=list)


def to_money(value) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return None


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def check_invoice(data: ExtractedInvoice | dict, allowed_categories: list[str], today: date | None = None) -> CheckedInvoice:
    """Contrôles déterministes appliqués à la proposition de l'IA (ou aux corrections de l'utilisateur)."""
    if isinstance(data, dict):
        data = ExtractedInvoice.model_validate({"confidence": 1, "category": None, **data})
    today = today or date.today()
    warnings: list[dict] = []

    def warn(code: str, message: str):
        warnings.append({"code": code, "message": message})

    lines: list[CheckedLine] = []
    for i, ln in enumerate(data.lines, start=1):
        qty = Decimal(str(ln.quantity)) if ln.quantity is not None else Decimal("1")
        unit = to_money(ln.unit_price)
        given = to_money(ln.amount)
        if unit is None and given is not None:
            unit = (given / qty).quantize(CENT, rounding=ROUND_HALF_UP) if qty else given
        if unit is None:
            warn("line_incomplete", f"Ligne {i} : prix manquant, ligne ignorée.")
            continue
        amount = (qty * unit).quantize(CENT, rounding=ROUND_HALF_UP)
        if given is not None and abs(amount - given) > TOLERANCE:
            warn("line_amount_mismatch", f"Ligne {i} : {qty} × {unit} = {amount}, la facture indique {given}.")
        tax_rate = Decimal(str(ln.tax_rate)).quantize(CENT) if ln.tax_rate is not None else None
        lines.append(CheckedLine(ln.description.strip()[:500], qty, unit, amount, tax_rate))

    ai_excl, ai_tax, ai_incl = to_money(data.total_excl_tax), to_money(data.total_tax), to_money(data.total_incl_tax)
    total_excl = sum((ln.amount for ln in lines), Decimal("0")) if lines else ai_excl
    if lines and ai_excl is not None and abs(total_excl - ai_excl) > TOLERANCE:
        warn("total_excl_mismatch", f"Somme des lignes = {total_excl}, total HT indiqué = {ai_excl}.")

    total_tax = ai_tax
    if total_tax is None and lines and all(ln.tax_rate is not None for ln in lines):
        total_tax = sum((ln.amount * ln.tax_rate / 100 for ln in lines), Decimal("0")).quantize(CENT, ROUND_HALF_UP)

    total_incl = (total_excl + total_tax) if (total_excl is not None and total_tax is not None) else ai_incl
    if total_incl is not None and ai_incl is not None and abs(total_incl - ai_incl) > TOLERANCE:
        warn("total_incl_mismatch", f"HT + TVA = {total_incl}, total TTC indiqué = {ai_incl}.")
    if total_incl is None:
        warn("total_missing", "Total TTC introuvable : à saisir pendant la validation.")
    elif total_incl <= 0:
        warn("total_not_positive", "Le total TTC n'est pas positif.")

    inv_date, due = _parse_date(data.invoice_date), _parse_date(data.due_date)
    if inv_date is None:
        warn("date_missing", "Date de facture introuvable.")
    elif inv_date > today + timedelta(days=1):
        warn("date_in_future", f"Date de facture dans le futur ({inv_date}).")
    if inv_date and due and due < inv_date:
        warn("due_before_date", "L'échéance précède la date de facture.")

    currency = (data.currency or "EUR").upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        warn("currency_invalid", f"Devise « {currency} » invalide, EUR utilisé.")
        currency = "EUR"

    category = data.category if data.category in allowed_categories else None
    if data.category and category is None:
        warn("category_unknown", f"Catégorie proposée « {data.category} » inconnue, ignorée.")

    if not data.supplier_name:
        warn("supplier_missing", "Fournisseur introuvable.")
    if data.confidence < 0.6:
        warn("low_confidence", "L'IA est peu sûre de son extraction : vérifiez chaque champ.")

    return CheckedInvoice(
        supplier_name=(data.supplier_name or None) and data.supplier_name.strip()[:200],
        invoice_number=(data.invoice_number or None) and data.invoice_number.strip()[:100],
        invoice_date=inv_date,
        due_date=due,
        currency=currency,
        lines=lines,
        total_excl_tax=total_excl,
        total_tax=total_tax,
        total_incl_tax=total_incl,
        category_name=category,
        warnings=warnings,
    )


def apply_checked(invoice: Invoice, checked: CheckedInvoice, category_ids: dict[str, object]) -> None:
    invoice.supplier_name = checked.supplier_name
    invoice.invoice_number = checked.invoice_number
    invoice.invoice_date = checked.invoice_date
    invoice.due_date = checked.due_date
    invoice.currency = checked.currency
    invoice.total_excl_tax = checked.total_excl_tax
    invoice.total_tax = checked.total_tax
    invoice.total_incl_tax = checked.total_incl_tax
    invoice.category_id = category_ids.get(checked.category_name) if checked.category_name else None
    invoice.lines = [
        InvoiceLine(
            position=i,
            description=ln.description,
            quantity=ln.quantity,
            unit_price=ln.unit_price,
            amount=ln.amount,
            tax_rate=ln.tax_rate,
        )
        for i, ln in enumerate(checked.lines)
    ]


# ---------- Lecture du PDF ----------


def pdf_to_text(content: bytes) -> str:
    try:
        reader = PdfReader(io.BytesIO(content))
        text = "\n".join((page.extract_text() or "") for page in reader.pages)
    except (PdfReadError, ValueError, KeyError) as exc:
        raise AppError("INVALID_FILE", "Ce fichier n'est pas un PDF lisible.", 422) from exc
    if len(text.strip()) < 20:
        raise AppError(
            "INVALID_FILE",
            "Aucun texte trouvé dans ce PDF (document scanné ?). L'OCR n'est pas inclus dans le MVP.",
            422,
        )
    return text


def org_categories(db: Session, organization_id) -> dict[str, object]:
    rows = db.execute(select(Category.name, Category.id).where(Category.organization_id == organization_id)).all()
    return {name: cid for name, cid in rows}


# ---------- Cas d'usage complet ----------


def import_invoice_pdf(
    db: Session,
    ctx: RequestContext,
    *,
    entity_id,
    file_name: str,
    content: bytes,
    simulate: str | None = None,
) -> Invoice:
    settings = get_settings()
    if len(content) > settings.max_upload_mb * 1024 * 1024:
        raise AppError("INVALID_FILE", f"Fichier trop lourd (max {settings.max_upload_mb} Mo).", 413)
    if not content.startswith(b"%PDF"):
        raise AppError("INVALID_FILE", "Seuls les fichiers PDF sont acceptés.", 415)

    entity = db.get(Entity, entity_id)
    if entity is None or entity.organization_id != ctx.organization_id:
        raise AppError("NOT_FOUND", "Entité introuvable.", 404)

    sha = hashlib.sha256(content).hexdigest()
    existing = db.scalar(select(Invoice).where(Invoice.organization_id == ctx.organization_id, Invoice.file_sha256 == sha))
    if existing:
        # Évite de repayer l'IA pour un fichier déjà importé
        raise AppError("DUPLICATE_FILE", "Ce fichier a déjà été importé.", 409, {"invoice_id": str(existing.id)})

    text = pdf_to_text(content)
    categories = org_categories(db, ctx.organization_id)

    extracted, usage = run_ai(
        db,
        ctx,
        feature="invoice_extraction",
        system=EXTRACTION_SYSTEM,
        user=extraction_user_prompt(text, list(categories), settings.ai_max_input_chars),
        schema_name="invoice_extraction",
        output_model=ExtractedInvoice,
        simulate=simulate,
    )
    checked = check_invoice(extracted, list(categories))

    invoice = Invoice(
        organization_id=ctx.organization_id,
        entity_id=entity.id,
        uploaded_by_id=ctx.user_id,
        status=InvoiceStatus.PENDING_REVIEW,
        file_name=file_name[:255],
        file_sha256=sha,
        source_text=text,
        ai_raw=extracted.model_dump(),
        ai_model=usage.model,
        ai_confidence=extracted.confidence,
        ai_warnings=checked.warnings,
    )
    apply_checked(invoice, checked, categories)
    db.add(invoice)
    db.flush()

    from app.services.matching import suggest_for_invoice

    suggest_for_invoice(db, invoice)
    db.commit()
    db.refresh(invoice)
    return invoice


def validate_invoice(db: Session, ctx: RequestContext, invoice: Invoice, corrected: dict | None) -> Invoice:
    """Contrôle humain : l'utilisateur confirme (et corrige éventuellement) la proposition de l'IA."""
    if invoice.status == InvoiceStatus.VALIDATED:
        raise AppError("CONFLICT", "Cette facture est déjà validée.", 409)
    categories = org_categories(db, ctx.organization_id)
    if corrected:
        checked = check_invoice(corrected, list(categories))
        blocking = [w for w in checked.warnings if w["code"] in ("total_missing", "total_not_positive")]
        if blocking:
            raise AppError("VALIDATION_ERROR", blocking[0]["message"], 422, {"warnings": checked.warnings})
        apply_checked(invoice, checked, categories)
        invoice.ai_warnings = checked.warnings
    elif invoice.total_incl_tax is None:
        raise AppError("VALIDATION_ERROR", "Total TTC manquant : corrigez la facture avant de la valider.", 422)

    invoice.status = InvoiceStatus.VALIDATED
    invoice.validated_by_id = ctx.user_id
    invoice.validated_at = datetime.now(UTC)
    invoice.source_text = None  # minimisation des données : le texte brut n'est plus utile
    db.flush()

    from app.services.matching import suggest_for_invoice

    suggest_for_invoice(db, invoice)
    db.commit()
    db.refresh(invoice)
    return invoice
