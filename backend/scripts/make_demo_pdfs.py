"""Génère des factures PDF FICTIVES dans samples/factures/. Usage : python -m scripts.make_demo_pdfs

Toutes les sociétés, numéros, IBAN et adresses sont inventés.
"""

from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

OUT = Path(__file__).resolve().parent.parent / "samples" / "factures"

INVOICES = [
    {
        "file": "technova_2026-11-03.pdf",
        "supplier": "TechNova SRL",
        "address": "Rue de l'Exemple 12, 1000 Bruxelles",
        "vat_id": "BE0000.000.001",
        "number": "TN-2026-1103",
        "date": "2026-11-03",
        "due": "2026-12-03",
        "client": "CashLens Demo Belgium SA",
        "lines": [("Ordinateur portable Pro 14", 2, "1239.67", "2479.34", 21)],
        "ht": "2479.34",
        "tva": "520.66",
        "ttc": "3000.00",
        "iban": "BE71 0961 2345 6769",
        "email": "facturation@technova.example",
    },
    {
        "file": "technova_2026-11-06_copie.pdf",
        "supplier": "TechNova SRL",
        "address": "Rue de l'Exemple 12, 1000 Bruxelles",
        "vat_id": "BE0000.000.001",
        "number": "TN-2026-1107",
        "date": "2026-11-06",
        "due": "2026-12-06",
        "client": "CashLens Demo Belgium SA",
        "lines": [("Ordinateur portable Pro 14", 2, "1239.67", "2479.34", 21)],
        "ht": "2479.34",
        "tva": "520.66",
        "ttc": "3000.00",
        "iban": "BE71 0961 2345 6769",
        "email": "facturation@technova.example",
    },
    {
        "file": "cloudbox_2026-10-01.pdf",
        "supplier": "CloudBox SA",
        "address": "Avenue Fictive 5, 1050 Ixelles",
        "vat_id": "BE0000.000.002",
        "number": "CB-10-2026",
        "date": "2026-10-01",
        "due": "2026-10-15",
        "client": "CashLens Demo Belgium SA",
        "lines": [("Abonnement stockage cloud Business (utilisateur)", 5, "10.00", "50.00", 21)],
        "ht": "50.00",
        "tva": "10.50",
        "ttc": "60.50",
        "iban": "BE68 5390 0754 7034",
        "email": "billing@cloudbox.example",
    },
    {
        "file": "cloudbox_2026-11-01.pdf",
        "supplier": "CloudBox SA",
        "address": "Avenue Fictive 5, 1050 Ixelles",
        "vat_id": "BE0000.000.002",
        "number": "CB-11-2026",
        "date": "2026-11-01",
        "due": "2026-11-15",
        "client": "CashLens Demo Belgium SA",
        "lines": [("Abonnement stockage cloud Business (utilisateur)", 5, "11.50", "57.50", 21)],
        "ht": "57.50",
        "tva": "12.08",
        "ttc": "69.58",
        "iban": "BE68 5390 0754 7034",
        "email": "billing@cloudbox.example",
    },
    {
        "file": "meetnow_2026-11-05.pdf",
        "supplier": "MeetNow BV",
        "address": "Voorbeeldstraat 3, 2000 Antwerpen",
        "vat_id": "BE0000.000.003",
        "number": "MN-558201",
        "date": "2026-11-05",
        "due": "2026-11-05",
        "client": "CashLens Demo Belgium SA",
        "lines": [("Abonnement visio Pro mensuel", 1, "12.39", "12.39", 21)],
        "ht": "12.39",
        "tva": "2.60",
        "ttc": "14.99",
        "iban": "BE43 0682 4532 8901",
        "email": "invoices@meetnow.example",
    },
    {
        "file": "hotel-lumiere_2026-11-14.pdf",
        "supplier": "Hôtel Lumière Lyon",
        "address": "1 place Imaginaire, 69002 Lyon",
        "vat_id": "FR00000000001",
        "number": "HL-2026-0912",
        "date": "2026-11-14",
        "due": "2026-11-14",
        "client": "CashLens Demo France SAS",
        "lines": [("Nuit chambre double", 2, "55.00", "110.00", 10)],
        "ht": "110.00",
        "tva": "11.00",
        "ttc": "121.00",
        "iban": "FR76 3000 6000 0112 3456 7890 189",
        "email": "reception@hotel-lumiere.example",
    },
]


def draw(inv: dict) -> None:
    c = canvas.Canvas(str(OUT / inv["file"]), pagesize=A4)
    c.setTitle(f"Facture {inv['number']} (fictive)")
    y = 800

    def line(text: str, size: int = 10, gap: int = 16):
        nonlocal y
        c.setFont("Helvetica", size)
        c.drawString(50, y, text)
        y -= gap

    line("FACTURE — document fictif de démonstration (projet CashLens)", 14, 28)
    line(f"Fournisseur : {inv['supplier']}")
    line(f"Adresse : {inv['address']}")
    line(f"N° TVA fournisseur : {inv['vat_id']}", gap=24)
    line(f"N° facture : {inv['number']}")
    line(f"Date : {inv['date']}")
    line(f"Échéance : {inv['due']}")
    line("Devise : EUR")
    line(f"Client : {inv['client']}", gap=28)
    line("Lignes (description | quantité | prix unitaire HT | total HT | TVA) :")
    for desc, qty, unit, total, rate in inv["lines"]:
        line(f"- {desc} | {qty} | {unit} | {total} | {rate}%")
    y -= 12
    line(f"Total HT : {inv['ht']}")
    line(f"Montant TVA : {inv['tva']}")
    line(f"Total TTC : {inv['ttc']}", 12, 32)
    line(f"Paiement par carte ou virement — IBAN : {inv['iban']}", 9)
    line(f"Contact : {inv['email']}", 9)
    c.showPage()
    c.save()


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for inv in INVOICES:
        draw(inv)
        print("écrit", OUT / inv["file"])


if __name__ == "__main__":
    main()
