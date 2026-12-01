"""Tests des règles métier pures (sans base ni API)."""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.services.ai.gateway import strict_schema
from app.services.ai.prompts import redact
from app.services.allocation import split_amount
from app.services.extraction import ExtractedInvoice, check_invoice
from app.services.insights import InsightsOutput
from app.services.matching import name_similarity, score_pair

D = Decimal


def test_split_exemple_du_cahier_des_charges():
    # 3 000 € : 60 % BE + 40 % projet FR → 1 800 € + 1 200 €, total inchangé
    assert split_amount(D("3000.00"), [D("60"), D("40")]) == [D("1800.00"), D("1200.00")]


@pytest.mark.parametrize("total", ["100.00", "10.00", "0.01", "999.99"])
def test_split_somme_exacte_au_centime(total):
    parts = split_amount(D(total), [D("33.33"), D("33.33"), D("33.34")])
    assert sum(parts) == D(total)


def _invoice(**overrides):
    data = {
        "supplier_name": "TechNova SRL",
        "invoice_number": "TN-1",
        "invoice_date": "2026-11-03",
        "due_date": "2026-12-03",
        "currency": "EUR",
        "lines": [{"description": "PC", "quantity": 2, "unit_price": 1239.67, "amount": 2479.34, "tax_rate": 21}],
        "total_excl_tax": 2479.34,
        "total_tax": 520.66,
        "total_incl_tax": 3000.00,
        "category": "Matériel informatique",
        "confidence": 0.9,
    }
    data.update(overrides)
    return ExtractedInvoice.model_validate(data)


def test_check_facture_coherente_sans_alerte():
    checked = check_invoice(_invoice(), ["Matériel informatique"], today=date(2026, 11, 24))
    assert checked.warnings == []
    assert checked.total_incl_tax == D("3000.00")
    assert checked.category_name == "Matériel informatique"


def test_le_serveur_recalcule_et_signale_les_incoherences():
    bad = _invoice(
        lines=[{"description": "PC", "quantity": 2, "unit_price": 1239.67, "amount": 2000, "tax_rate": 21}],
        total_incl_tax=3500,
        category="Catégorie inventée",
        invoice_date="2030-01-01",
        confidence=0.3,
    )
    checked = check_invoice(bad, ["Matériel informatique"], today=date(2026, 11, 24))
    codes = {w["code"] for w in checked.warnings}
    assert {"line_amount_mismatch", "total_incl_mismatch", "category_unknown", "date_in_future", "low_confidence"} <= codes
    assert checked.lines[0].amount == D("2479.34")  # quantité × prix, pas la valeur de l'IA
    assert checked.total_incl_tax == D("3000.00")
    assert checked.category_name is None


def test_rapprochement_score():
    inv = SimpleNamespace(total_incl_tax=D("3000.00"), invoice_date=date(2026, 11, 3), currency="EUR", supplier_name="TechNova SRL")
    tx = SimpleNamespace(amount=D("3000.00"), booking_date=date(2026, 11, 5), currency="EUR", merchant="TECHNOVA")
    score, reasons = score_pair(inv, tx)
    assert score >= 0.9 and "Montant identique" in reasons
    tx.amount = D("2500.00")
    assert score_pair(inv, tx)[0] == 0


def test_similarite_des_noms_ignore_formes_juridiques_et_accents():
    assert name_similarity("Hôtel Lumière Lyon", "HOTEL LUMIERE LYON") == 1.0
    assert name_similarity("TechNova SRL", "TECHNOVA") == 1.0


def test_schema_strict_pour_openrouter():
    def walk(node):
        if isinstance(node, dict):
            if node.get("type") == "object" and "properties" in node:
                assert node["additionalProperties"] is False
                assert set(node["required"]) == set(node["properties"])
            assert "$ref" not in node and "minimum" not in node
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    for model in (ExtractedInvoice, InsightsOutput):
        walk(strict_schema(model))


def test_pseudonymisation_avant_envoi_a_l_ia():
    text = "IBAN BE71 0961 2345 6769, contact compta@exemple.be, tél. +32 2 123 45 67, date 05/11/2026, total 3000.00"
    out = redact(text)
    assert "BE71" not in out and "compta@" not in out and "123 45 67" not in out
    assert "05/11/2026" in out and "3000.00" in out
