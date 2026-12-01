"""Import d'une facture PDF : texte → IA → contrôles serveur → BROUILLON à relire (InvoiceDraft).

Principe clé du projet : l'IA PROPOSE, le serveur VÉRIFIE et CALCULE, l'humain VALIDE.
Rien n'est une facture tant que l'utilisateur n'a pas relu et confirmé le brouillon
(POST /invoice-drafts/{id}/confirm).
"""

import hashlib
import io
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from pydantic import BaseModel, Field
from pypdf import PdfReader
from pypdf.errors import PdfReadError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import clock
from app.core.config import get_settings
from app.core.errors import conflict, invalid_file
from app.deps import RequestContext
from app.models import Category, Document, Invoice, InvoiceDraft, Supplier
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
    today = today or clock.today()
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


# ---------- Lecture du PDF ----------


def check_pdf_file(file_name: str, content: bytes) -> None:
    """Contrôles du fichier (mêmes règles que le frontend : PDF, non vide, ≤ 5 Mo)."""
    problems = []
    if not file_name.lower().endswith(".pdf"):
        problems.append({"field": "file", "message": "Le fichier doit être un PDF (.pdf)."})
    if not content:
        problems.append({"field": "file", "message": "Le fichier est vide."})
    elif not content.startswith(b"%PDF"):
        problems.append({"field": "file", "message": "Le contenu n'est pas celui d'un PDF."})
    if len(content) > get_settings().max_pdf_bytes:
        problems.append({"field": "file", "message": "Le fichier dépasse 5 Mo."})
    if problems:
        raise invalid_file(problems)


def pdf_to_text(content: bytes) -> str:
    try:
        reader = PdfReader(io.BytesIO(content))
        text = "\n".join((page.extract_text() or "") for page in reader.pages)
    except (PdfReadError, ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
        # pypdf lève des erreurs variées sur un fichier corrompu
        raise invalid_file([{"field": "file", "message": "Ce fichier n'est pas un PDF lisible."}]) from exc
    if len(text.strip()) < 20:
        raise invalid_file(
            [{"field": "file", "message": "Aucun texte trouvé dans ce PDF (document scanné ?). L'OCR n'est pas inclus."}]
        )
    return text


# ---------- Brouillon renvoyé au frontend ----------


def to_cents(value: Decimal | None) -> int | None:
    return None if value is None else int((value * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


_LEGAL_FORMS = r"\b(sa|srl|sprl|sas|sarl|bv|nv|gmbh|ltd|inc|sasu|eurl)\b"


def normalize_name(name: str | None) -> str:
    import unicodedata

    if not name:
        return ""
    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    name = re.sub(_LEGAL_FORMS, " ", name)
    name = re.sub(r"[^a-z0-9]+", " ", name)
    return " ".join(name.split())


def find_or_create_supplier(db: Session, organization_id: str, name: str | None, category: str | None) -> Supplier | None:
    """Fournisseur connu au nom proche ; sinon il est créé (le formulaire du frontend exige un fournisseur
    existant). L'utilisateur peut en choisir un autre avant de confirmer."""
    if not name:
        return None
    wanted = normalize_name(name)
    for supplier in db.scalars(select(Supplier).where(Supplier.organization_id == organization_id)):
        if normalize_name(supplier.name) == wanted:
            return supplier
    supplier = Supplier(organization_id=organization_id, name=name, country="OTHER", vat_number=None, category=category or "")
    db.add(supplier)
    db.flush()
    return supplier


def _field(value, provenance: str, confidence_bp: int | None) -> dict:
    return {"value": value, "provenance": provenance, "confidence_bp": confidence_bp if value is not None else None}


def import_invoice_pdf(db: Session, ctx: RequestContext, *, file_name: str, content: bytes, simulate: str | None = None) -> InvoiceDraft:
    check_pdf_file(file_name, content)
    sha256 = hashlib.sha256(content).hexdigest()
    # Coût IA : un PDF déjà enregistré comme facture n'est pas renvoyé au modèle.
    already = db.scalar(
        select(Invoice.number)
        .join(Document, Invoice.document_id == Document.id)
        .where(Invoice.organization_id == ctx.organization_id, Document.sha256 == sha256, Invoice.status != "cancelled")
        .limit(1)
    )
    if already:
        raise conflict(
            f"Ce fichier a déjà été importé (facture {already}).",
            [{"field": "file", "message": "Fichier déjà importé : l'IA n'a pas été rappelée."}],
        )
    text = pdf_to_text(content)
    categories ={c.name: c.id for c in db.scalars(select(Category).where(Category.organization_id == ctx.organization_id))}

    settings = get_settings()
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
    confidence = round(extracted.confidence * 10_000)
    supplier = find_or_create_supplier(db, ctx.organization_id, checked.supplier_name, checked.category_name)

    document = Document(
        organization_id=ctx.organization_id,
        file_name=file_name[:255],
        size_bytes=len(content),
        sha256=sha256,
        content=content,
        uploaded_at=clock.now(),
        uploaded_by_user_id=ctx.user_id,
    )
    db.add(document)
    db.flush()

    draft = InvoiceDraft(organization_id=ctx.organization_id, user_id=ctx.user_id, document_id=document.id, payload={})
    db.add(draft)
    db.flush()
    draft.payload = {
        "id": draft.id,
        "file_name": file_name,
        "supplier_name": _field(checked.supplier_name, "ai_extracted", confidence),
        "supplier_id": _field(supplier.id if supplier else None, "ai_suggested", confidence),
        "number": _field(checked.invoice_number, "ai_extracted", confidence),
        "issue_date": _field(checked.invoice_date.isoformat() if checked.invoice_date else None, "ai_extracted", confidence),
        "due_date": _field(checked.due_date.isoformat() if checked.due_date else None, "ai_extracted", confidence),
        "total_excl_vat_cents": _field(to_cents(checked.total_excl_tax), "ai_extracted", confidence),
        "vat_cents": _field(to_cents(checked.total_tax), "ai_extracted", confidence),
        "total_incl_vat_cents": _field(to_cents(checked.total_incl_tax), "ai_extracted", confidence),
        "category_id": _field(categories.get(checked.category_name) if checked.category_name else None, "ai_suggested", confidence),
        "lines": [
            {
                "description": _field(ln.description, "ai_extracted", confidence),
                "total_excl_vat_cents": _field(to_cents(ln.amount), "ai_extracted", confidence),
            }
            for ln in checked.lines
        ],
        "tokens_used": usage.input_tokens + usage.output_tokens,
        "simulated": usage.mode != "live",
    }
    draft.ai_model = usage.model
    draft.ai_warnings = checked.warnings
    db.commit()
    db.refresh(draft)
    return draft
