"""Scénarios complets par l'API, avec le jeu de démo (le même que le frontend) et l'IA simulée."""

from tests.conftest import API, FRONT_DEMO, pdf

CSV_HEADER = "date;libelle;contrepartie;montant;sens;categorie\n"


def csv_file(text: str, name: str = "releve.csv"):
    return {"file": (name, text.encode("utf-8"), "text/csv")}


def invoice_input(**overrides):
    data = {
        "entityId": "ent-be",
        "supplierId": "sup-bureau",
        "categoryId": "cat-office",
        "number": "BC-90001",
        "issueDate": "2026-11-18",
        "dueDate": "2026-12-18",
        "lines": [{"description": "Classeurs", "quantity": 10, "unitPriceCents": 450, "vatRateBp": 2100}],
    }
    data.update(overrides)
    return data


# ---------- Authentification ----------


def test_connexion_session_et_deconnexion(client, login):
    bad = client.post(f"{API}/auth/login", json={"email": "alice.admin@cashlens-demo.test", "password": "faux"})
    assert bad.status_code == 401 and bad.json()["error"]["code"] == "UNAUTHENTICATED"
    assert client.get(f"{API}/invoices").json()["error"]["code"] == "UNAUTHENTICATED"

    api = login("alice")
    session = api.get("/auth/session")
    assert session["user"] == {
        "id": "usr-alice",
        "organizationId": "org-lumen",
        "firstName": "Alice",
        "lastName": "Martin",
        "email": "alice.admin@cashlens-demo.test",
        "role": "admin",
        "entityIds": ["ent-be", "ent-fr"],
        "jobTitle": "Directrice financière",
        "active": True,
    }
    assert session["expiresAt"].endswith("Z")
    api.post("/auth/logout", expected=204)
    api.get("/auth/session", expected=401)


def test_inscription(client):
    r = client.post(f"{API}/auth/signup", json={"firstName": "Zoé", "lastName": "Test", "email": "zoe@exemple.test", "password": "court"})
    assert r.status_code == 422 and r.json()["error"]["details"][0]["field"] == "password"
    r = client.post(
        f"{API}/auth/signup", json={"firstName": "Zoé", "lastName": "Test", "email": "zoe@exemple.test", "password": "motdepasse"}
    )
    assert r.status_code == 201
    user = r.json()["user"]
    assert (user["organizationId"], user["role"], user["entityIds"]) == ("org-lumen", "member", ["ent-be"])
    again = client.post(
        f"{API}/auth/signup", json={"firstName": "Zoé", "lastName": "Test", "email": "ZOE@exemple.test", "password": "motdepasse"}
    )
    assert again.json()["error"]["details"] == [{"field": "email", "message": "Cet e-mail est déjà utilisé."}]


# ---------- Droits et visibilité ----------


def test_roles_et_isolation_des_entites(login):
    chloe = login("chloe")  # manager Belgique
    assert [e["id"] for e in chloe.get("/entities")] == ["ent-be"]
    assert chloe.get("/invoices?entityId=ent-fr", expected=403)["error"]["code"] == "FORBIDDEN"
    chloe.get("/invoices/inv-004", expected=404)  # facture française : on ne révèle pas son existence
    chloe.post("/invoices", json=invoice_input(), expected=403)  # pas invoices:write

    emma = login("emma")  # collaboratrice : ses cartes seulement
    emma.get("/invoices", expected=403)
    assert {t["cardId"] for t in emma.get("/transactions")["items"]} == {"card-be-emma"}

    # La transaction de l'exemple (payée par la Belgique) est visible du manager France car 40 % lui est imputé.
    david = login("david")
    tx = david.get("/transactions/tx-be-101")
    assert [(i["entityId"], i["amountCents"]) for i in tx["imputations"]] == [("ent-be", 180_000), ("ent-fr", 120_000)]


def test_tableau_de_bord_exemple_obligatoire(login):
    alice = login("alice")
    period = "from=2026-09-15&to=2026-09-15"
    org = alice.get(f"/dashboard/summary?{period}")["spend"]
    be = alice.get(f"/dashboard/summary?entityId=ent-be&{period}")["spend"]
    fr = alice.get(f"/dashboard/summary?entityId=ent-fr&{period}")["spend"]
    assert (org["imputedTotalCents"], org["paidTotalCents"]) == (300_000, 300_000)
    assert (be["imputedTotalCents"], be["paidTotalCents"]) == (180_000, 300_000)
    assert (fr["imputedTotalCents"], fr["paidTotalCents"]) == (120_000, 0)
    assert org["byUser"] == [{"key": "usr-alice", "amountCents": 300_000}]


# ---------- Factures ----------


def test_saisie_manuelle_doublon_correction_et_contestation(login):
    alice = login("alice")
    inv = alice.post("/invoices", json=invoice_input(), expected=201)
    assert (inv["status"], inv["provenance"], inv["totalExclVatCents"], inv["vatCents"], inv["totalInclVatCents"]) == (
        "approved", "validated", 4_500, 945, 5_445,
    )
    dup = alice.post("/invoices", json=invoice_input(number=" bc-90001 "), expected=409)
    assert dup["error"]["details"] == [{"field": "number", "message": f"Doublon de la facture {inv['id']}."}]
    alice.post("/invoices?allowDuplicate=true", json=invoice_input(number="bc-90001"), expected=201)

    fixed = alice.put(f"/invoices/{inv['id']}", json=invoice_input(number="BC-90002", lines=[
        {"description": "Classeurs", "quantity": 12, "unitPriceCents": 450, "vatRateBp": 2100}
    ]))
    assert (fixed["provenance"], fixed["totalInclVatCents"]) == ("user_corrected", 6_534)
    disputed = alice.post(f"/invoices/{inv['id']}/reject", json={"reason": "  Quantité fausse "})
    assert (disputed["status"], disputed["disputeReason"]) == ("disputed", "Quantité fausse")

    alice.put("/invoices/inv-001", json=invoice_input(number="X-1"), expected=409)  # payée : non modifiable
    bad = alice.post("/invoices", json=invoice_input(dueDate="2026-01-01"), expected=422)
    assert bad["error"]["details"][0]["field"] == "dueDate"


def test_liste_filtree_triee_et_paginee(login):
    alice = login("alice")
    page = alice.get("/invoices?pageSize=5&page=2")
    assert (page["total"], page["page"], page["pageSize"], len(page["items"])) == (13, 2, 5, 5)
    fr = alice.get("/invoices?entityId=ent-fr&pageSize=100")["items"]
    assert "inv-001" in {i["id"] for i in fr}  # payée par la Belgique mais en partie imputée à la France
    totals = [i["totalInclVatCents"] for i in alice.get("/invoices?sortBy=totalInclVatCents&pageSize=100")["items"]]
    assert totals == sorted(totals)


def test_import_pdf_brouillon_puis_confirmation(login, client):
    bruno = login("bruno")
    draft = bruno.post("/invoices/import-pdf", files={"file": ("technova.pdf", pdf("technova_2026-11-03.pdf"), "application/pdf")})
    assert draft["simulated"] is True and draft["tokensUsed"] > 0
    assert draft["number"] == {"value": "TN-2026-1103", "provenance": "ai_extracted", "confidenceBp": 9200}
    assert draft["totalInclVatCents"]["value"] == 300_000
    assert draft["categoryId"] == {"value": "cat-hardware", "provenance": "ai_suggested", "confidenceBp": 9200}
    supplier_id = draft["supplierId"]["value"]  # fournisseur inconnu : créé pour pouvoir être choisi
    assert any(s["id"] == supplier_id and s["name"] == "TechNova SRL" for s in bruno.get("/suppliers"))

    body = invoice_input(supplierId=supplier_id, categoryId="cat-hardware", number="TN-2026-1103", issueDate="2026-11-03",
                         dueDate="2026-12-03", lines=[{"description": "Ordinateur", "quantity": 2, "unitPriceCents": 123_967, "vatRateBp": 2100}])
    inv = bruno.post(f"/invoice-drafts/{draft['id']}/confirm", json=body)
    assert (inv["status"], inv["provenance"], inv["totalInclVatCents"]) == ("approved", "recorded", 300_000)
    assert inv["sourceDocument"]["fileName"] == "technova.pdf"
    document = client.get(inv["sourceDocument"]["url"], headers=bruno.headers)
    assert document.status_code == 200 and document.content.startswith(b"%PDF")
    bruno.post(f"/invoice-drafts/{draft['id']}/confirm", json=body, expected=404)  # brouillon consommé
    tokens = bruno.get("/ai/usage/summary")["totalTokens"]
    again = bruno.post("/invoices/import-pdf", files={"file": ("copie.pdf", pdf("technova_2026-11-03.pdf"), "application/pdf")}, expected=409)
    assert "TN-2026-1103" in again["error"]["message"]
    assert bruno.get("/ai/usage/summary")["totalTokens"] == tokens  # l'IA n'a pas été rappelée


def test_import_pdf_de_demo_du_frontend_reconnait_le_fournisseur(login):
    draft = login("alice").post(
        "/invoices/import-pdf", files={"file": ("facture-demo.pdf", (FRONT_DEMO / "facture-demo.pdf").read_bytes(), "application/pdf")}
    )
    assert draft["supplierId"]["value"] == "sup-bureau" and draft["totalInclVatCents"]["value"] == 5_445


def test_erreurs_pdf_et_ia(login):
    alice = login("alice")
    fake = alice.post("/invoices/import-pdf", files={"file": ("faux.pdf", b"pas un pdf", "application/pdf")}, expected=422)
    assert fake["error"]["code"] == "INVALID_FILE" and fake["error"]["details"][0]["field"] == "file"
    before = alice.get("/ai/usage/summary")["totalTokens"]
    files = {"file": ("technova.pdf", pdf("technova_2026-11-03.pdf"), "application/pdf")}
    down = alice.post("/invoices/import-pdf", files=files, headers={"X-Simulate-Error": "ai_timeout"}, expected=503)
    assert down["error"]["code"] == "AI_UNAVAILABLE"
    quota = alice.post("/invoices/import-pdf", files=files, headers={"X-Simulate-Error": "ai_quota"}, expected=429)
    assert quota["error"]["code"] == "AI_QUOTA_EXCEEDED"
    assert alice.get("/ai/usage/summary")["totalTokens"] == before  # un appel en échec ne consomme rien


def test_quota_reel_de_l_offre(login, settings):
    settings.quota_pro_tokens = 1_000  # quota déjà dépassé par la consommation de novembre du jeu de démo
    alice = login("alice")
    assert alice.get("/ai/usage/summary")["quotaExceeded"] is True
    files = {"file": ("technova.pdf", pdf("technova_2026-11-03.pdf"), "application/pdf")}
    assert alice.post("/invoices/import-pdf", files=files, expected=429)["error"]["code"] == "AI_QUOTA_EXCEEDED"


# ---------- Transactions, CSV, allocations ----------


def test_import_csv_apercu_doublons_et_erreurs(login):
    bruno = login("bruno")
    text = (
        CSV_HEADER
        + "2026-11-19;CB LIBRAIRIE DU CENTRE;Librairie du Centre;23,90;debit;OFFICE\n"
        + "2026-11-03;VIR BUREAU ET CO 55821;Bureau & Co;302,45;debit;\n"
    )
    preview = bruno.post("/transactions/import-csv/preview", files=csv_file(text), data={"bankAccountId": "ba-be-1"})
    assert [r["duplicate"] for r in preview["rows"]] == [False, True]

    result = bruno.post("/transactions/import-csv", files=csv_file(text), data={"bankAccountId": "ba-be-1"}, expected=201)
    assert result["batch"]["rowCount"] == 1 and result["batch"]["entityId"] == "ent-be"
    assert result["transactions"][0]["categoryId"] == "cat-office" and result["transactions"][0]["amountCents"] == 2_390
    assert [r["line"] for r in result["skippedDuplicates"]] == [3]
    again = bruno.post("/transactions/import-csv", files=csv_file(text), data={"bankAccountId": "ba-be-1"}, expected=409)
    assert again["error"]["code"] == "CONFLICT"

    invalid = bruno.post(
        "/transactions/import-csv", files=csv_file((FRONT_DEMO / "transactions-invalide.csv").read_text("utf-8")),
        data={"bankAccountId": "ba-be-1"}, expected=422,
    )
    assert invalid["error"]["code"] == "INVALID_FILE" and invalid["error"]["details"][0]["field"].startswith("ligne")
    not_csv = {"file": ("releve.txt", text.encode("utf-8"), "text/plain")}
    bruno.post("/transactions/import-csv", files=not_csv, data={"bankAccountId": "ba-be-1"}, expected=422)

    # Le fichier d'exemple du frontend s'importe tel quel.
    ok = bruno.post(
        "/transactions/import-csv", files=csv_file((FRONT_DEMO / "transactions-valide.csv").read_text("utf-8")),
        data={"bankAccountId": "ba-fr-1"}, expected=201,
    )
    assert ok["batch"]["rowCount"] >= 1


def test_allocations_sur_la_transaction(login):
    bruno = login("bruno")
    allocations = bruno.put("/transactions/tx-be-103/allocations", json={"allocations": [
        {"entityId": "ent-be", "costCenterId": "cc-be-ops", "percentBp": 3334},
        {"entityId": "ent-fr", "costCenterId": None, "percentBp": 3333},
        {"entityId": "ent-fr", "costCenterId": "cc-fr-paris", "percentBp": 3333},
    ]})
    assert [a["amountCents"] for a in allocations] == [43_308, 43_296, 43_296]
    assert sum(a["amountCents"] for a in allocations) == 129_900

    bad = bruno.put("/transactions/tx-be-103/allocations", json={"allocations": [{"entityId": "ent-be", "percentBp": 5000}]}, expected=422)
    assert "100 %" in bad["error"]["details"][0]["message"]
    wrong_cc = bruno.put("/transactions/tx-be-103/allocations", json={"allocations": [
        {"entityId": "ent-be", "costCenterId": "cc-fr-paris", "percentBp": 10_000}
    ]}, expected=422)
    assert wrong_cc["error"]["details"][0]["field"] == "allocations.0.costCenterId"
    bruno.put("/transactions/tx-be-001/allocations", json={"allocations": []}, expected=422)  # crédit

    assert bruno.put("/transactions/tx-be-103/allocations", json={"allocations": []}) == []
    tx = bruno.get("/transactions/tx-be-103")
    assert tx["imputations"] == [{"entityId": "ent-be", "costCenterId": None, "percentBp": 10_000, "amountCents": 129_900, "implicit": True}]


def test_categorie_corrigee(login):
    bruno = login("bruno")
    tx = bruno.patch("/transactions/tx-be-104", json={"categoryId": "cat-office"})
    assert (tx["categoryId"], tx["categoryProvenance"]) == ("cat-office", "user_corrected")


# ---------- Rapprochements ----------


def test_confirmer_une_suggestion_passe_la_facture_a_payee(login):
    bruno = login("bruno")
    rec = bruno.post("/reconciliations/rec-007/confirm")
    assert rec["status"] == "confirmed" and rec["decidedByUserId"] == "usr-bruno"
    inv = bruno.get("/invoices/inv-006")
    assert (inv["status"], inv["paidAt"]) == ("paid", "2026-11-18")
    assert bruno.post("/reconciliations/rec-007/confirm", expected=409)["error"]["code"] == "CONFLICT"
    assert bruno.get("/transactions/tx-be-004")["missingReceipt"] is False

    rejected = bruno.post("/reconciliations/rec-009/reject", json={"reason": "Écart non justifié"})
    assert (rejected["status"], rejected["rejectionReason"]) == ("rejected", "Écart non justifié")


def test_rapprochement_manuel_et_preconditions(login):
    bruno = login("bruno")
    to_review = bruno.post("/reconciliations", json={"invoiceId": "inv-009", "transactionId": "tx-be-103"}, expected=409)
    assert "Validez d’abord la facture" in to_review["error"]["message"]
    credit = bruno.post("/reconciliations", json={"invoiceId": "inv-006", "transactionId": "tx-be-001"}, expected=422)
    assert credit["error"]["code"] == "VALIDATION_ERROR"
    rec = bruno.post("/reconciliations", json={"invoiceId": "inv-006", "transactionId": "tx-be-004"}, expected=201)
    assert (rec["origin"], rec["status"], rec["amountDifferenceCents"]) == ("manual", "confirmed", 0)


def test_suggestions_calculees(login):
    bruno = login("bruno")
    bruno.post("/invoices", json=invoice_input(number="LIB-1", lines=[
        {"description": "Livres", "quantity": 1, "unitPriceCents": 2_390, "vatRateBp": 0}
    ]), expected=201)
    bruno.post("/transactions/import-csv", files=csv_file(CSV_HEADER + "2026-11-19;CB LIBRAIRIE LIB-1;Librairie;23,90;debit;\n"),
               data={"bankAccountId": "ba-be-1"}, expected=201)
    created = bruno.post("/reconciliations/suggest")
    assert len(created) == 1 and created[0]["matchReasons"] == ["Montant identique", "Date proche", "Fournisseur reconnu"]
    assert bruno.post("/reconciliations/suggest") == []  # déjà suggéré


# ---------- Budgets, abonnements, IA, RGPD ----------


def test_budgets(login):
    alice = login("alice")
    statuses = {s["budget"]["id"]: s for s in alice.get("/budgets")}
    assert statuses["bud-be-it-2026-11"]["overBudget"] is True
    detail = alice.get("/budgets/bud-fr-paris-2026-11")
    assert sum(ln["amountCents"] for ln in detail["lines"]) == detail["status"]["consumedCents"]

    body = {"entityId": "ent-fr", "categoryId": None, "costCenterId": "cc-be-it", "label": "X", "month": "2026-12", "amountCents": 100}
    assert alice.post("/budgets", json=body, expected=422)["error"]["details"][0]["field"] == "costCenterId"
    created = alice.post("/budgets", json={**body, "costCenterId": None}, expected=201)
    alice.put(f"/budgets/{created['id']}", json={**body, "costCenterId": None, "amountCents": 200})
    alice.delete(f"/budgets/{created['id']}")
    login("chloe").post("/budgets", json={**body, "entityId": "ent-be", "costCenterId": None}, expected=403)


def test_echeances(login):
    dues = login("alice").get("/due-items")
    assert ("invoice_due", "inv-005", True) in {(d["kind"], d["sourceId"], d["overdue"]) for d in dues}


def test_analyse_ia_puis_decision(login):
    alice = login("alice")
    open_before = {i["id"] for i in alice.get("/ai/insights?status=open")}
    result = alice.post("/ai/insights/analyze")
    assert {i["id"] for i in result} >= open_before  # les analyses déjà connues ne sont pas dupliquées
    types = [i["type"] for i in result]
    assert types.count("duplicate") == 1 and types.count("price_increase") == 1
    assert alice.get("/ai/usage/summary")["byFeature"]

    dismissed = alice.post("/ai/insights/ins-001/dismiss")
    assert (dismissed["status"], dismissed["decidedByUserId"]) == ("dismissed", "usr-alice")
    alice.post("/ai/insights/ins-001/resolve", expected=409)


def test_categories_crud(login):
    alice = login("alice")
    cat = alice.post("/categories", json={"code": "TRAINING", "name": "Formation"}, expected=201)
    assert alice.post("/categories", json={"code": "TRAINING", "name": "X"}, expected=422)["error"]["details"][0]["field"] == "code"
    alice.put(f"/categories/{cat['id']}", json={"code": "TRAINING", "name": "Formations"})
    alice.delete(f"/categories/{cat['id']}")
    assert alice.delete("/categories/cat-office", expected=409)["error"]["code"] == "CONFLICT"


def test_cartes(login):
    alice = login("alice")
    body = {"entityId": "ent-fr", "holderUserId": "usr-chloe", "label": "Carte", "last4": "1234", "network": "visa",
            "status": "active", "monthlyLimitCents": 100_000, "expiresAt": "2028-01"}
    assert alice.post("/cards", json=body, expected=422)["error"]["details"][0]["field"] == "holderUserId"
    card = alice.post("/cards", json={**body, "holderUserId": "usr-david"}, expected=201)
    assert alice.put(f"/cards/{card['id']}", json={**body, "holderUserId": "usr-david", "status": "blocked"})["status"] == "blocked"
    login("bruno").post("/cards", json=body, expected=403)


def test_export_et_suppression_du_compte(login, client):
    emma = login("emma")
    export = emma.post("/privacy/export")
    assert '"cards"' in export["content"] and export["fileName"].endswith(".json")
    request = emma.post("/privacy/deletion-requests", json={"scope": "my_account"}, expected=201)
    assert request["status"] == "completed"
    emma.get("/auth/session", expected=401)
    r = client.post(f"{API}/auth/login", json={"email": "emma.collab@cashlens-demo.test", "password": "demo"})
    assert r.status_code == 401
    alice = login("alice")
    assert alice.get("/users/usr-emma")["lastName"] == "supprimé"
    assert alice.get("/cards/card-be-emma")["status"] == "blocked"


def test_suppression_des_donnees_de_l_organisation(login):
    login("bruno").post("/privacy/deletion-requests", json={"scope": "organization"}, expected=403)
    alice = login("alice")
    alice.post("/privacy/deletion-requests", json={"scope": "organization"}, expected=201)
    assert alice.get("/invoices")["total"] == 0 and alice.get("/transactions")["total"] == 0
    assert len(alice.get("/privacy/deletion-requests")) == 1


def test_format_d_erreur_unique(client, login):
    alice = login("alice")
    missing = alice.get("/route-inconnue", expected=404)
    assert missing["error"]["code"] == "NOT_FOUND"
    invalid = alice.post("/invoices", json={"entityId": "ent-be"}, expected=422)
    assert invalid["error"]["code"] == "VALIDATION_ERROR" and isinstance(invalid["error"]["details"], list)
    assert client.get("/health").json()["status"] == "ok"
