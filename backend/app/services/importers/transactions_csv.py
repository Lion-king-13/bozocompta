"""Lecture d'un relevé bancaire CSV — même format et mêmes messages que frontend/src/services/transactions/csvParser.ts.

- UTF-8, séparateur `;`, première ligne = en-tête (ordre libre) ;
- colonnes obligatoires `date;libelle;contrepartie;montant;sens` + `categorie` facultative (code, ex. TRAVEL) ;
- `date` AAAA-MM-JJ ; `montant` positif, virgule ou point décimal (23,90) ; `sens` = debit | credit.
Une seule ligne invalide → INVALID_FILE avec le détail par ligne, rien n'est importé.
"""

import re
from dataclasses import dataclass
from datetime import date

from app.core.config import get_settings
from app.core.errors import invalid_file

REQUIRED_COLUMNS = ("date", "libelle", "contrepartie", "montant", "sens")
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_AMOUNT = re.compile(r"^(-)?(\d{1,3}(?:[.,]\d{3})*|\d+)(?:[.,](\d{1,2}))?$")


@dataclass
class ParsedRow:
    line: int
    date: date
    label: str
    counterparty: str
    amount_cents: int
    direction: str
    category_code: str | None


def parse_amount_to_cents(text: str) -> int | None:
    cleaned = re.sub(r"[\s  €]", "", text).lstrip("+")
    if not cleaned:
        return None
    match = _AMOUNT.match(cleaned)
    if not match:
        return None
    minus, int_part, decimals = match.group(1), match.group(2), match.group(3) or ""
    cents = int(re.sub(r"[.,]", "", int_part)) * 100 + int(decimals.ljust(2, "0"))
    return -cents if minus and cents else cents


def _iso_date(text: str) -> date | None:
    if not _ISO_DATE.match(text):
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def parse_bank_csv(text: str) -> tuple[list[ParsedRow], list[dict]]:
    errors: list[dict] = []
    rows: list[ParsedRow] = []
    lines = re.split(r"\r?\n", text.removeprefix("﻿"))
    if all(not ln.strip() for ln in lines):
        return rows, [{"field": "file", "message": "Le fichier est vide."}]
    header = [h.strip().lower() for h in lines[0].split(";")]
    missing = [c for c in REQUIRED_COLUMNS if c not in header]
    if missing:
        return rows, [{"field": "ligne 1", "message": f"Colonnes manquantes : {', '.join(missing)}."}]

    for index, raw in enumerate(lines[1:]):
        line = index + 2
        if not raw.strip():
            continue
        cells = [c.strip() for c in raw.split(";")]
        if len(cells) != len(header):
            errors.append({"field": f"ligne {line}", "message": f"{len(header)} colonnes attendues, {len(cells)} trouvées."})
            continue

        def get(name: str, cells=cells) -> str:
            return cells[header.index(name)] if name in header else ""

        booking = _iso_date(get("date"))
        amount = parse_amount_to_cents(get("montant"))
        direction = get("sens").lower()
        problems = []
        if booking is None:
            problems.append("date invalide (AAAA-MM-JJ attendu)")
        if not get("libelle"):
            problems.append("libellé vide")
        if amount is None or amount <= 0:
            problems.append("montant invalide (positif attendu)")
        if direction not in ("debit", "credit"):
            problems.append("sens invalide (debit ou credit)")
        if problems:
            errors.append({"field": f"ligne {line}", "message": ", ".join(problems)})
            continue
        rows.append(ParsedRow(line, booking, get("libelle"), get("contrepartie"), amount, direction, get("categorie") or None))

    if not rows and not errors:
        errors.append({"field": "file", "message": "Aucune transaction dans le fichier."})
    return rows, errors


def check_csv(file_name: str, content_type: str | None, content: bytes) -> list[ParsedRow]:
    """Contrôles communs à l'aperçu et à l'import : type, taille, encodage, puis parsing ligne par ligne."""
    if not (file_name.lower().endswith(".csv") or (content_type or "").startswith("text/csv")):
        raise invalid_file([{"field": "file", "message": "Le fichier doit être un CSV (.csv)."}])
    if len(content) > get_settings().max_csv_bytes:
        raise invalid_file([{"field": "file", "message": "Le fichier dépasse 1 Mo."}])
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise invalid_file([{"field": "file", "message": "Le fichier doit être encodé en UTF-8."}]) from exc
    rows, errors = parse_bank_csv(text)
    if errors:
        raise invalid_file(errors)
    return rows


def duplicate_key(account_id: str, booking: date, amount_cents: int, direction: str, label: str) -> str:
    """Doublon : même compte, date, montant, sens et libellé (casse ignorée)."""
    return "|".join((account_id, booking.isoformat(), str(amount_cents), direction, label.strip().lower()))
