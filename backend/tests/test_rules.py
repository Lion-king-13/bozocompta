"""Tests des règles métier pures (sans API) : mêmes résultats attendus que les tests du frontend."""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.services.ai.gateway import strict_schema
from app.services.ai.mock_responses import invoice_extraction
from app.services.ai.prompts import redact
from app.services.extraction import ExtractedInvoice, check_invoice, normalize_name
from app.services.finance import (
    compute_due_items,
    compute_imputed_lines,
    compute_line,
    compute_spend_report,
    suggest_matches,
    validate_allocation_inputs,
)
from app.services.importers.transactions_csv import parse_amount_to_cents, parse_bank_csv
from app.services.insights import InsightsOutput
from app.services.money import add_months, allocate_by_percentages, apply_rate, divide_rounded, format_cents, ratio_bp

D = Decimal


# ---------- Argent (centimes, points de base) ----------


def test_arrondi_commercial():
    assert divide_rounded(5, 2) == 3 and divide_rounded(-5, 2) == -3 and divide_rounded(4, 3) == 1
    assert apply_rate(247_934, 2100) == 52_066  # TVA 21 % de l'exemple → 520,66 €


def test_exemple_obligatoire_60_40():
    assert allocate_by_percentages(300_000, [6000, 4000]) == [180_000, 120_000]


@pytest.mark.parametrize("total", [10_000, 1_000, 1, 99_999, 17_545])
def test_plus_grand_reste_sans_perte(total):
    parts = allocate_by_percentages(total, [3334, 3333, 3333])
    assert sum(parts) == total


def test_plus_grand_reste_comme_le_frontend():
    assert allocate_by_percentages(10_000, [3334, 3333, 3333]) == [3334, 3333, 3333]
    assert allocate_by_percentages(129_900, [7000, 3000]) == [90_930, 38_970]
    assert allocate_by_percentages(100, [3333, 3333, 3334]) == [33, 33, 34]


def test_ratio_et_format():
    assert ratio_bp(60_500, 50_000) == 12_100
    assert ratio_bp(0, 0) == 0
    assert format_cents(80_000).replace(" ", " ").replace(" ", " ") == "800,00 €"


def test_ajout_de_mois_fin_de_mois():
    assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert add_months(date(2026, 11, 30), 3) == date(2027, 2, 28)


def test_ligne_de_facture_tva_par_ligne():
    assert compute_line(20, 450, 2100) == {"total_excl_vat_cents": 9_000, "vat_cents": 1_890, "total_incl_vat_cents": 10_890}


# ---------- Dépenses : payé par / imputé à ----------


def _tx(tid, entity, amount, direction="debit", card=None, day=date(2026, 9, 15), category=None):
    return SimpleNamespace(
        id=tid, entity_id=entity, amount_cents=amount, direction=direction, card_id=card, booking_date=day, category_id=category
    )


def _alloc(entity, cc, bp, amount):
    return SimpleNamespace(entity_id=entity, cost_center_id=cc, percent_bp=bp, amount_cents=amount)


def test_exemple_compte_une_seule_fois_et_distingue_paye_impute():
    txs = [_tx("t1", "ent-be", 300_000, card="card-be-alice"), _tx("t2", "ent-be", 50_000, direction="credit")]
    allocs = {"t1": [_alloc("ent-be", None, 6000, 180_000), _alloc("ent-fr", "cc-fr-paris", 4000, 120_000)]}
    lines = compute_imputed_lines(txs, allocs, {"card-be-alice": "usr-alice"}, date(2026, 1, 1), date(2026, 12, 31))
    org = compute_spend_report(lines, date(2026, 1, 1), date(2026, 12, 31))
    be = compute_spend_report(lines, date(2026, 1, 1), date(2026, 12, 31), "ent-be")
    fr = compute_spend_report(lines, date(2026, 1, 1), date(2026, 12, 31), "ent-fr")
    assert (org["imputed_total_cents"], org["paid_total_cents"], org["transaction_count"]) == (300_000, 300_000, 1)
    assert (be["imputed_total_cents"], be["paid_total_cents"]) == (180_000, 300_000)
    assert (fr["imputed_total_cents"], fr["paid_total_cents"]) == (120_000, 0)
    assert org["by_user"] == [{"key": "usr-alice", "amount_cents": 300_000}]
    assert fr["by_cost_center"] == [{"key": "cc-fr-paris", "amount_cents": 120_000}]


def test_utilisateur_limite_ne_compte_que_ses_entites():
    txs = [_tx("t1", "ent-be", 300_000)]
    allocs = {"t1": [_alloc("ent-be", None, 6000, 180_000), _alloc("ent-fr", None, 4000, 120_000)]}
    lines = compute_imputed_lines(txs, allocs, {}, date(2026, 1, 1), date(2026, 12, 31))
    report = compute_spend_report(lines, date(2026, 1, 1), date(2026, 12, 31), restrict_to={"ent-fr"})
    assert (report["imputed_total_cents"], report["paid_total_cents"]) == (120_000, 0)


def test_validation_des_allocations():
    ok = [{"entity_id": "ent-be", "cost_center_id": None, "percent_bp": 6000}, {"entity_id": "ent-fr", "cost_center_id": "cc", "percent_bp": 4000}]
    assert validate_allocation_inputs(ok) is None
    assert "100 %" in validate_allocation_inputs([{"entity_id": "ent-be", "cost_center_id": None, "percent_bp": 5000}])
    double = [{"entity_id": "ent-be", "cost_center_id": None, "percent_bp": 5000}] * 2
    assert "deux fois" in validate_allocation_inputs(double)


# ---------- Échéances et rapprochements ----------


def test_echeances_abonnements_et_factures_en_retard():
    sub = SimpleNamespace(
        id="s", entity_id="e", status="active", next_renewal_date=date(2026, 11, 30), frequency="monthly", name="S", amount_cents=100
    )
    late = SimpleNamespace(id="i", entity_id="e", status="approved", due_date=date(2026, 11, 19), number="N", total_incl_vat_cents=500)
    items = compute_due_items([sub], [late], date(2026, 11, 20), date(2026, 12, 31), date(2026, 11, 20))
    assert [(i["kind"], i["due_date"], i["overdue"]) for i in items] == [
        ("invoice_due", date(2026, 11, 19), True),
        ("subscription_renewal", date(2026, 11, 30), False),
        ("subscription_renewal", date(2026, 12, 30), False),
    ]


def test_suggestion_ecart_faible_signale():
    inv = SimpleNamespace(id="inv", status="approved", supplier_id="sup", number="DELTA-2026-311", total_incl_vat_cents=172_800,
                          issue_date=date(2026, 10, 20), due_date=date(2026, 11, 19))
    tx = SimpleNamespace(id="tx", direction="debit", amount_cents=172_000, counterparty_name="Cabinet Juridique Delta",
                         label="VIR CABINET DELTA", booking_date=date(2026, 11, 5))
    [match] = suggest_matches([inv], [tx], [], {"sup": "Cabinet Juridique Delta"})
    assert match.amount_difference_cents == -800 and match.score_bp == 6000
    assert match.reasons[0] == "Fournisseur reconnu" and match.reasons[-1].startswith("Écart de montant de 8,00")
    tx.counterparty_name = "Inconnu"
    assert suggest_matches([inv], [tx], [], {"sup": "Cabinet Juridique Delta"}) == []


# ---------- Import CSV ----------


def test_csv_valide_et_montants():
    rows, errors = parse_bank_csv("date;libelle;contrepartie;montant;sens;categorie\n2026-11-19;CB LIBRAIRIE;Librairie;23,90;debit;OFFICE\n")
    assert errors == [] and rows[0].amount_cents == 2_390 and rows[0].category_code == "OFFICE"
    assert parse_amount_to_cents("1.250,00") == 125_000 and parse_amount_to_cents("abc") is None


def test_csv_erreurs_par_ligne():
    _, errors = parse_bank_csv("date;libelle;contrepartie;montant;sens\n20-11-2026;;X;-3;sortie\n")
    assert errors == [
        {"field": "ligne 2", "message": "date invalide (AAAA-MM-JJ attendu), libellé vide, montant invalide (positif attendu), "
         "sens invalide (debit ou credit)"}
    ]
    assert parse_bank_csv("a;b\n1;2")[1][0]["message"].startswith("Colonnes manquantes")


# ---------- IA : contrôles serveur ----------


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
    assert checked.lines[0].amount == D("2479.34")
    assert checked.category_name is None


def test_mock_ia_lit_la_facture_de_demo_du_frontend():
    text = (
        "Catégories autorisées : Fournitures\n\n<document>\nFournisseur : Bureau & Co (fictif)\nNumero : BC-56010\n"
        "Date : 2026-11-18    Echeance : 2026-12-18\nClasseurs a levier (x10) ...... 45,00 EUR HT\n"
        "TVA 21 % ...................... 9,45 EUR\nTotal TTC ..................... 54,45 EUR\n</document>"
    )
    out = invoice_extraction(text)
    assert (out["supplier_name"], out["invoice_number"], out["due_date"]) == ("Bureau & Co", "BC-56010", "2026-12-18")
    assert (out["total_tax"], out["total_incl_tax"], out["category"]) == (9.45, 54.45, "Fournitures")
    assert out["lines"][0]["amount"] == 45.0


def test_noms_normalises():
    assert normalize_name("TechNova SRL") == normalize_name("TECHNOVA") == "technova"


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
