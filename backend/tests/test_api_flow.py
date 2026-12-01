"""Scénario de démo complet via l'API : importer → extraire → rapprocher → valider → répartir → analyser."""

from decimal import Decimal

from sqlalchemy import select

from app.models import AIUsage, CostCenter, Invoice, User
from app.seed import seed_demo
from tests.conftest import SAMPLES, upload

ALL_PDFS = [
    "technova_2026-11-03.pdf",
    "technova_2026-11-06_copie.pdf",
    "cloudbox_2026-10-01.pdf",
    "cloudbox_2026-11-01.pdf",
    "meetnow_2026-11-05.pdf",
]


def import_csv(client, headers):
    return client.post(
        "/api/transactions/import",
        headers=headers,
        files={"file": ("tx.csv", (SAMPLES / "transactions_demo.csv").read_bytes(), "text/csv")},
    )


def test_scenario_complet(client, demo, alice, db):
    be, fr = demo["entities"]["BE"], demo["entities"]["FR"]

    # 1. Import + extraction IA → facture « à valider »
    r = upload(client, alice, be, "technova_2026-11-03.pdf")
    assert r.status_code == 201, r.text
    inv = r.json()
    assert inv["status"] == "pending_review"
    assert inv["supplier_name"] == "TechNova SRL"
    assert inv["total_incl_tax"] == "3000.00"
    assert inv["ai_generated"] and inv["ai_model"] == "mock/cashlens-demo"
    assert inv["ai_warnings"] == []
    cats = {c["name"]: c["id"] for c in client.get("/api/categories", headers=alice).json()}
    assert inv["category_id"] == cats["Matériel informatique"]

    # 2. Même fichier une seconde fois → refusé sans rappeler l'IA
    r = upload(client, alice, be, "technova_2026-11-03.pdf")
    assert r.status_code == 409 and r.json()["error"]["code"] == "DUPLICATE_FILE"

    for name in ALL_PDFS[1:]:
        assert upload(client, alice, be, name).status_code == 201
    assert upload(client, alice, fr, "hotel-lumiere_2026-11-14.pdf").status_code == 201

    # 3. Import CSV → rapprochements suggérés (jamais confirmés automatiquement)
    r = import_csv(client, alice)
    report = r.json()
    assert report["imported"] == 12 and report["errors"] == []
    assert report["suggestions_created"] >= 5
    assert import_csv(client, alice).json()["duplicates"] == 12  # ré-import sans doublon

    sugg = client.get("/api/reconciliations", headers=alice).json()
    technova = [s for s in sugg if s["transaction"]["merchant"] == "TECHNOVA SRL"]
    assert len(technova) == 2  # le paiement de 3 000 € ressemble aux deux factures TechNova
    assert all(s["status"] == "suggested" for s in sugg)

    # 4. Confirmation humaine → l'autre suggestion devient caduque
    target = next(s for s in technova if s["invoice_id"] == inv["id"])
    r = client.post(f"/api/reconciliations/{target['id']}/confirm", headers=alice)
    assert r.json()["status"] == "confirmed"
    other = next(s for s in technova if s["id"] != target["id"])
    recs = client.get(f"/api/invoices/{other['invoice_id']}/reconciliations", headers=alice).json()
    assert recs[0]["status"] == "rejected"

    # 5. Validation humaine
    r = client.post(f"/api/invoices/{inv['id']}/validate", headers=alice, json={})
    assert r.json()["status"] == "validated"
    db.expire_all()
    stored = db.scalar(select(Invoice).where(Invoice.status == "validated"))
    assert stored.source_text is None  # texte brut effacé après validation
    assert stored.paid_with_card_id is not None  # carte héritée de la transaction rapprochée

    # 6. Répartition 60 % BE / 40 % projet FR
    cost_centers = {c.name: c.id for c in db.scalars(select(CostCenter))}
    body = {
        "items": [
            {"entity_id": str(be), "percentage": "60"},
            {"cost_center_id": str(cost_centers["Projet Lancement FR"]), "percentage": "40"},
        ]
    }
    r = client.put(f"/api/invoices/{inv['id']}/allocations", headers=alice, json=body)
    assert [a["amount"] for a in r.json()] == ["1800.00", "1200.00"]
    body["items"][0]["percentage"] = "70"
    r = client.put(f"/api/invoices/{inv['id']}/allocations", headers=alice, json=body)
    assert r.status_code == 422 and r.json()["error"]["code"] == "ALLOCATION_INVALID"

    # 7. Conseils IA enregistrés
    r = client.post("/api/ai/insights/generate", headers=alice)
    assert r.status_code == 200, r.text
    kinds = {i["kind"] for i in r.json()["insights"]}
    assert {"duplicate", "price_increase", "redundant_subscription"} <= kinds
    redundant = next(i for i in r.json()["insights"] if i["kind"] == "redundant_subscription")
    assert Decimal(redundant["estimated_monthly_saving"]) == Decimal("12.00")
    assert len(client.get("/api/ai/insights", headers=alice).json()) == len(r.json()["insights"])

    # 8. Suivi de consommation : 6 extractions + 1 analyse
    usage = client.get("/api/ai/usage", headers=alice).json()
    assert usage["calls_used"] == 7 and usage["tokens_used"] > 0 and usage["ai_mode"] == "mock"


def test_correction_humaine_recalcule_les_totaux(client, demo, alice):
    inv = upload(client, alice, demo["entities"]["FR"], "hotel-lumiere_2026-11-14.pdf").json()
    assert inv["category_id"] is not None
    corrections = {
        "supplier_name": "Hôtel Lumière Lyon",
        "invoice_date": "2026-11-14",
        "currency": "EUR",
        "lines": [{"description": "Nuit chambre double", "quantity": "3", "unit_price": "55.00", "tax_rate": "10"}],
    }
    r = client.post(f"/api/invoices/{inv['id']}/validate", headers=alice, json={"corrections": corrections})
    out = r.json()
    assert out["status"] == "validated"
    assert (out["total_excl_tax"], out["total_tax"], out["total_incl_tax"]) == ("165.00", "16.50", "181.50")


def test_quatre_erreurs_simulables_et_quota(client, demo, alice, db, settings):
    be = demo["entities"]["BE"]
    expected = {"ai_timeout": (503, "AI_UNAVAILABLE"), "ai_invalid_json": (502, "AI_INVALID_RESPONSE"), "ai_quota": (429, "AI_QUOTA_EXCEEDED")}
    for header, (status, code) in expected.items():
        r = upload(client, alice, be, "meetnow_2026-11-05.pdf", {"X-Simulate-Error": header})
        assert r.status_code == status and r.json()["error"]["code"] == code
        assert r.json()["error"]["details"]["simulated"] is True
    # rien n'a été enregistré et les erreurs simulées ne consomment pas le quota
    assert client.get("/api/invoices", headers=alice).json() == []
    assert client.get("/api/ai/usage", headers=alice).json()["calls_used"] == 0

    # Vrai dépassement de quota du palier gratuit
    settings.quota_free_calls = 1
    assert upload(client, alice, be, "meetnow_2026-11-05.pdf").status_code == 201
    r = upload(client, alice, be, "cloudbox_2026-10-01.pdf")
    assert r.status_code == 429 and r.json()["error"]["details"]["calls_limit"] == 1


def test_reponse_ia_invalide_journalisee(client, demo, alice, db, monkeypatch):
    from app.services.ai import mock_responses

    monkeypatch.setattr(mock_responses, "invoice_extraction", lambda user: {"supplier_name": 42})
    r = upload(client, alice, demo["entities"]["BE"], "meetnow_2026-11-05.pdf")
    assert r.status_code == 502 and r.json()["error"]["code"] == "AI_INVALID_RESPONSE"
    row = db.scalar(select(AIUsage))
    assert row.status == "error" and row.total_tokens > 0  # tokens comptés même en cas d'échec


def test_isolation_entre_organisations(client, demo, alice, db):
    inv = upload(client, alice, demo["entities"]["BE"], "meetnow_2026-11-05.pdf").json()
    other = seed_demo(db, org_name="Autre Société", email_domain="autre.test")
    intruder = {"X-User-Id": str(other["users"]["Alice Martin"])}
    assert client.get(f"/api/invoices/{inv['id']}", headers=intruder).status_code == 404
    assert client.get("/api/invoices", headers=intruder).json() == []
    assert client.delete(f"/api/invoices/{inv['id']}", headers=intruder).status_code == 404
    # import dans une entité d'une autre organisation refusé
    assert upload(client, intruder, demo["entities"]["BE"], "cloudbox_2026-10-01.pdf").status_code == 404


def test_fichiers_invalides_et_authentification(client, demo, alice):
    be = str(demo["entities"]["BE"])
    r = client.post("/api/invoices/upload", headers=alice, data={"entity_id": be}, files={"file": ("x.pdf", b"hello", "application/pdf")})
    assert r.status_code == 415
    r = client.post("/api/invoices/upload", data={"entity_id": be}, files={"file": ("x.pdf", b"%PDF-1.4", "application/pdf")})
    assert r.status_code == 401 and r.json()["error"]["code"] == "UNAUTHENTICATED"
    bad_csv = b"date;amount;merchant\n2026-13-45;abc;X\n2026-11-01;10,50;Boulangerie\n"
    r = client.post("/api/transactions/import", headers=alice, data={"entity_id": be}, files={"file": ("t.csv", bad_csv, "text/csv")})
    assert r.json()["imported"] == 1 and r.json()["errors"][0]["line"] == 2


def test_suppression_rgpd(client, demo, alice, db):
    inv = upload(client, alice, demo["entities"]["BE"], "meetnow_2026-11-05.pdf").json()
    assert client.delete(f"/api/invoices/{inv['id']}", headers=alice).status_code == 204
    assert client.get(f"/api/invoices/{inv['id']}", headers=alice).status_code == 404
    assert db.scalar(select(User).limit(1)) is not None
