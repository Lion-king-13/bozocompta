"""Jeu de démonstration FICTIF — le MÊME que celui du frontend (frontend/src/mocks/dataset), avec les mêmes
identifiants : en mode `http`, l'application affiche exactement les données de la démo `mock`.

Groupe Lumen : Lumen Belgium SRL et Lumen France SAS, 6 collaborateurs (un par rôle), 7 cartes,
13 factures, 15 transactions, l'exemple obligatoire (3 000 € payés par Alice avec la carte belge,
répartis 60 % Belgique / 40 % Projet France), budgets, abonnements, analyses et consommation IA.

Mot de passe de tous les comptes : DEMO_PASSWORD (« demo » par défaut).
"""

from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import hash_password
from app.models import (
    AIInsight,
    AIUsage,
    Allocation,
    BankAccount,
    Budget,
    Card,
    Category,
    CostCenter,
    Document,
    Entity,
    ImportBatch,
    Invoice,
    InvoiceLine,
    Organization,
    Reconciliation,
    Subscription,
    Supplier,
    Transaction,
    User,
    UserEntity,
)
from app.services.ai.usage import indicative_cost_cents
from app.services.finance import compute_line

ORG = "org-lumen"


def _d(text: str) -> date:
    return date.fromisoformat(text)


def _dt(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


USERS = [
    ("usr-alice", "Alice", "Martin", "alice.admin@cashlens-demo.test", "admin", ["ent-be", "ent-fr"], "Directrice financière"),
    ("usr-bruno", "Bruno", "Lefèvre", "bruno.comptable@cashlens-demo.test", "finance", ["ent-be", "ent-fr"], "Comptable"),
    ("usr-chloe", "Chloé", "Dubois", "chloe.manager@cashlens-demo.test", "manager", ["ent-be"], "Responsable Belgique"),
    ("usr-david", "David", "Moreau", "david.manager@cashlens-demo.test", "manager", ["ent-fr"], "Responsable France"),
    ("usr-emma", "Emma", "Janssens", "emma.collab@cashlens-demo.test", "member", ["ent-be", "ent-fr"], "Chargée de marketing"),
    ("usr-farid", "Farid", "Benali", "farid.collab@cashlens-demo.test", "member", ["ent-fr"], "Chef de projet"),
]

SUPPLIERS = [
    ("sup-infomat", "InfoMatériel SRL", "BE", "BE0000.000.100", "Matériel informatique"),
    ("sup-agence", "Agence Créative Bruxelles", "BE", "BE0000.000.101", "Marketing"),
    ("sup-cloud", "Nuage Hébergement SRL", "BE", "BE0000.000.102", "Logiciels & cloud"),
    ("sup-bureau", "Bureau & Co", "BE", "BE0000.000.103", "Fournitures"),
    ("sup-telecom", "TéléLink", "FR", "FR00000000104", "Télécom"),
    ("sup-delta", "Cabinet Juridique Delta", "FR", "FR00000000105", "Honoraires"),
    ("sup-dataviz", "DataViz Pro", "OTHER", None, "Logiciels & cloud"),
    ("sup-chartboard", "ChartBoard", "OTHER", None, "Logiciels & cloud"),
    ("sup-transport", "Transports Rapides", "BE", "BE0000.000.108", "Logistique"),
]

CATEGORIES = [
    ("cat-hardware", "HARDWARE", "Matériel informatique"),
    ("cat-software", "SOFTWARE", "Logiciels & cloud"),
    ("cat-marketing", "MARKETING", "Marketing"),
    ("cat-office", "OFFICE", "Fournitures"),
    ("cat-telecom", "TELECOM", "Télécom"),
    ("cat-legal", "LEGAL", "Honoraires"),
    ("cat-logistics", "LOGISTICS", "Logistique"),
    ("cat-travel", "TRAVEL", "Déplacements & repas"),
]

COST_CENTERS = [
    ("cc-be-it", "ent-be", "department", "BE-IT", "Informatique", True),
    ("cc-be-ops", "ent-be", "department", "BE-OPS", "Opérations", True),
    ("cc-be-mkt", "ent-be", "department", "BE-MKT", "Marketing", True),
    ("cc-be-erp", "ent-be", "project", "BE-ERP", "Migration ERP", True),
    ("cc-fr-ops", "ent-fr", "department", "FR-OPS", "Opérations", True),
    ("cc-fr-adm", "ent-fr", "department", "FR-ADM", "Administration", True),
    ("cc-fr-paris", "ent-fr", "project", "FR-PARIS", "Projet France — Lancement Paris", True),
    ("cc-fr-salon25", "ent-fr", "project", "FR-SALON25", "Salon 2025 (clôturé)", False),
]

CARDS = [
    ("card-be-alice", "ent-be", "usr-alice", "Carte Alice — Belgique", "0412", "visa", "active", 1_000_000, "2028-09"),
    ("card-fr-alice", "ent-fr", "usr-alice", "Carte Alice — France", "7781", "mastercard", "active", 500_000, "2028-03"),
    ("card-be-emma", "ent-be", "usr-emma", "Carte Emma — marketing", "0417", "visa", "active", 150_000, "2027-12"),
    ("card-be-emma-old", "ent-be", "usr-emma", "Ancienne carte Emma", "1166", "visa", "expired", 150_000, "2026-06"),
    ("card-be-chloe", "ent-be", "usr-chloe", "Carte Chloé — opérations", "2291", "mastercard", "active", 500_000, "2027-05"),
    ("card-fr-farid", "ent-fr", "usr-farid", "Carte Farid — projets", "7730", "visa", "active", 100_000, "2027-08"),
    ("card-fr-david", "ent-fr", "usr-david", "Carte David", "5108", "mastercard", "blocked", 300_000, "2027-02"),
]

# (id, entité, date, libellé, contrepartie, montant, sens, catégorie, carte)
TRANSACTIONS = [
    ("tx-be-001", "ent-be", "2026-09-01", "VIREMENT CLIENT ALPHA", "Client Alpha SA", 2_500_000, "credit", None, None),
    ("tx-be-002", "ent-be", "2026-10-29", "DOMICILIATION NUAGE HEBERGEMENT NH-2026-0918", "Nuage Hébergement SRL", 60_500, "debit",
     "cat-software", None),
    ("tx-be-003", "ent-be", "2026-11-03", "VIR BUREAU ET CO 55821", "Bureau & Co", 30_245, "debit", "cat-office", None),
    ("tx-be-004", "ent-be", "2026-11-18", "DOMICILIATION NUAGE HEBERGEMENT", "Nuage Hébergement SRL", 60_500, "debit", "cat-software", None),
    ("tx-be-005", "ent-be", "2026-10-15", "VIREMENT CLIENT BETA", "Client Beta SRL", 1_200_000, "credit", None, None),
    # EXEMPLE OBLIGATOIRE : UN paiement de 3 000,00 € par Alice avec la carte de l'entité belge.
    ("tx-be-101", "ent-be", "2026-09-15", "CB INFOMATERIEL SRL IM-2026-0412", "InfoMatériel SRL", 300_000, "debit", "cat-hardware", "card-be-alice"),
    ("tx-be-102", "ent-be", "2026-11-01", "CB DATAVIZ PRO", "DataViz Pro", 17_545, "debit", "cat-software", "card-be-emma"),
    ("tx-be-103", "ent-be", "2026-11-10", "CB TECHSTORE ONLINE", "TechStore Online", 129_900, "debit", "cat-hardware", "card-be-chloe"),
    ("tx-be-104", "ent-be", "2026-11-12", "CB RESTAURANT LE MIDI", "Restaurant Le Midi", 4_590, "debit", "cat-travel", "card-be-emma"),
    ("tx-fr-001", "ent-fr", "2026-09-02", "VIREMENT CLIENT GAMMA", "Client Gamma SAS", 3_000_000, "credit", None, None),
    ("tx-fr-002", "ent-fr", "2026-10-31", "PRLV TELELINK TL-10-2026-7781", "TéléLink", 25_199, "debit", "cat-telecom", None),
    ("tx-fr-003", "ent-fr", "2026-11-19", "PRLV TELELINK", "TéléLink", 26_399, "debit", "cat-telecom", None),
    ("tx-fr-004", "ent-fr", "2026-11-05", "VIR CABINET DELTA", "Cabinet Juridique Delta", 172_000, "debit", "cat-legal", None),
    ("tx-fr-101", "ent-fr", "2026-11-03", "CB CHARTBOARD", "ChartBoard", 12_000, "debit", "cat-software", "card-fr-farid"),
    ("tx-fr-102", "ent-fr", "2026-11-15", "CB TAXI PARIS", "Taxi Paris", 6_800, "debit", "cat-travel", "card-fr-alice"),
]

# (id, transaction, entité, centre de coûts, pourcentage bp, montant)
ALLOCATIONS = [
    ("alloc-001a", "tx-be-101", "ent-be", None, 6000, 180_000),
    ("alloc-001b", "tx-be-101", "ent-fr", "cc-fr-paris", 4000, 120_000),
    ("alloc-002", "tx-be-002", "ent-be", "cc-be-it", 10_000, 60_500),
    ("alloc-004", "tx-be-004", "ent-be", "cc-be-it", 10_000, 60_500),
    ("alloc-102", "tx-be-102", "ent-be", "cc-be-mkt", 10_000, 17_545),
    ("alloc-103a", "tx-be-103", "ent-be", "cc-be-ops", 7000, 90_930),
    ("alloc-103b", "tx-be-103", "ent-fr", "cc-fr-paris", 3000, 38_970),
    ("alloc-fr-002", "tx-fr-002", "ent-fr", "cc-fr-ops", 10_000, 25_199),
    ("alloc-fr-004a", "tx-fr-004", "ent-fr", "cc-fr-adm", 5000, 86_000),
    ("alloc-fr-004b", "tx-fr-004", "ent-fr", "cc-fr-paris", 5000, 86_000),
]

VAT_BE, VAT_FR, VAT_REVERSE_CHARGE = 2100, 2000, 0

# (id, entité, fournisseur, numéro, émission, échéance, statut, catégorie, provenance, lignes, payée le, motif)
INVOICES = [
    ("inv-001", "ent-be", "sup-infomat", "IM-2026-0412", "2026-09-15", "2026-09-15", "paid", "cat-hardware", "recorded",
     [("Lot de matériel informatique (portables et écrans)", 1, 247_934, VAT_BE)], "2026-09-15", None),
    ("inv-002", "ent-be", "sup-cloud", "NH-2026-0918", "2026-09-30", "2026-10-30", "paid", "cat-software", "recorded",
     [("Hébergement serveurs — septembre", 1, 45_000, VAT_BE), ("Sauvegarde externalisée", 1, 5_000, VAT_BE)], "2026-10-29", None),
    ("inv-003", "ent-be", "sup-bureau", "BC-55821", "2026-10-05", "2026-11-04", "paid", "cat-office", "recorded",
     [("Ramettes de papier A4", 20, 450, VAT_BE), ("Cartouches d'encre", 4, 3_999, VAT_BE)], "2026-11-03", None),
    ("inv-004", "ent-fr", "sup-telecom", "TL-10-2026-7781", "2026-10-02", "2026-11-01", "paid", "cat-telecom", "recorded",
     [("Forfaits mobiles", 6, 2_500, VAT_FR), ("Fibre bureau", 1, 5_999, VAT_FR)], "2026-10-31", None),
    ("inv-005", "ent-fr", "sup-delta", "DELTA-2026-311", "2026-10-20", "2026-11-19", "approved", "cat-legal", "recorded",
     [("Conseil juridique — contrats clients (heures)", 8, 18_000, VAT_FR)], None, None),
    ("inv-006", "ent-be", "sup-cloud", "NH-2026-1031", "2026-10-31", "2026-11-30", "approved", "cat-software", "recorded",
     [("Hébergement serveurs — octobre", 1, 45_000, VAT_BE), ("Sauvegarde externalisée", 1, 5_000, VAT_BE)], None, None),
    ("inv-007", "ent-be", "sup-dataviz", "DVP-88412", "2026-11-01", "2026-11-01", "paid", "cat-software", "recorded",
     [("Licences DataViz Pro — novembre", 5, 2_900, VAT_BE)], "2026-11-01", None),
    ("inv-008", "ent-fr", "sup-chartboard", "CB-2026-11-0042", "2026-11-03", "2026-11-03", "paid", "cat-software", "recorded",
     [("Licences ChartBoard — novembre", 4, 2_500, VAT_FR)], "2026-11-03", None),
    ("inv-009", "ent-be", "sup-transport", "TR-7741", "2026-11-06", "2026-12-06", "to_review", "cat-logistics", "ai_extracted",
     [("Livraison matériel salon", 1, 38_000, VAT_BE)], None, None),
    ("inv-010", "ent-be", "sup-transport", "TR-7741-B", "2026-11-08", "2026-12-08", "to_review", "cat-logistics", "ai_extracted",
     [("Livraison matériel salon", 1, 38_000, VAT_BE)], None, None),
    ("inv-011", "ent-fr", "sup-telecom", "TL-11-2026-8012", "2026-11-02", "2026-12-02", "approved", "cat-telecom", "recorded",
     [("Forfaits mobiles", 6, 2_500, VAT_FR), ("Fibre bureau", 1, 6_999, VAT_FR)], None, None),
    ("inv-012", "ent-fr", "sup-delta", "DELTA-2026-298", "2026-09-25", "2026-10-25", "cancelled", "cat-legal", "recorded",
     [("Honoraires (facture annulée)", 1, 50_000, VAT_FR)], None, None),
    ("inv-013", "ent-fr", "sup-agence", "BXL-2026-0450", "2026-10-28", "2026-11-27", "disputed", "cat-marketing", "user_corrected",
     [("Déclinaison des visuels pour le salon (autoliquidation)", 1, 80_000, VAT_REVERSE_CHARGE)], None,
     "Déclinaisons non commandées : montant contesté auprès de l’agence."),
]

# (id, facture, transaction, statut, confiance, raisons, écart, suggéré le, décidé le, motif de rejet)
RECONCILIATIONS = [
    ("rec-001", "inv-001", "tx-be-101", "confirmed", 9800, ["Montant identique", "Référence IM-2026-0412 dans le libellé"], 0,
     "2026-09-16T07:00:00Z", "2026-09-16T09:12:00Z", None),
    ("rec-002", "inv-002", "tx-be-002", "confirmed", 9600, ["Montant identique", "Référence NH-2026-0918 dans le libellé"], 0,
     "2026-11-19T08:01:00Z", "2026-11-19T09:00:00Z", None),
    ("rec-003", "inv-003", "tx-be-003", "confirmed", None, ["Rapprochement manuel"], 0, "2026-11-19T09:05:00Z", "2026-11-19T09:05:00Z", None),
    ("rec-004", "inv-007", "tx-be-102", "confirmed", 9900, ["Montant identique", "Fournisseur reconnu", "Même date"], 0,
     "2026-11-02T07:00:00Z", "2026-11-02T08:30:00Z", None),
    ("rec-005", "inv-004", "tx-fr-002", "confirmed", 9700, ["Montant identique", "Référence TL-10-2026-7781 dans le libellé"], 0,
     "2026-11-19T08:06:00Z", "2026-11-19T09:10:00Z", None),
    ("rec-006", "inv-008", "tx-fr-101", "confirmed", 9500, ["Montant identique", "Fournisseur reconnu"], 0,
     "2026-11-04T07:00:00Z", "2026-11-04T10:00:00Z", None),
    ("rec-007", "inv-006", "tx-be-004", "suggested", 8800, ["Montant identique", "Fournisseur récurrent"], 0, "2026-11-19T08:02:00Z", None, None),
    ("rec-008", "inv-011", "tx-fr-003", "suggested", 9100, ["Montant identique", "Fournisseur reconnu"], 0, "2026-11-19T08:07:00Z", None, None),
    ("rec-009", "inv-005", "tx-fr-004", "suggested", 6200, ["Fournisseur reconnu", "Écart de montant de 8,00 €"], -800,
     "2026-11-06T07:00:00Z", None, None),
    ("rec-010", "inv-013", "tx-fr-004", "rejected", 4100, ["Date proche"], 92_000, "2026-11-06T07:00:00Z", "2026-11-06T10:00:00Z",
     "Montant sans rapport avec la facture."),
]

BUDGETS = [
    ("bud-be-2026-11", "ent-be", None, None, "Lumen Belgium — novembre", "2026-11", 300_000),
    ("bud-be-it-2026-11", "ent-be", None, "cc-be-it", "Informatique Belgique — novembre", "2026-11", 50_000),
    ("bud-fr-software-2026-11", "ent-fr", "cat-software", None, "Logiciels France — novembre", "2026-11", 15_000),
    ("bud-fr-paris-2026-11", "ent-fr", None, "cc-fr-paris", "Projet France — novembre", "2026-11", 150_000),
]

SUBSCRIPTIONS = [
    ("sub-cloud", "ent-be", "sup-cloud", "cat-software", "cc-be-it", None, "Hébergement serveurs", 60_500, "monthly",
     "2025-01-30", "2026-11-30", "active"),
    ("sub-dataviz", "ent-be", "sup-dataviz", "cat-software", "cc-be-mkt", "card-be-emma", "DataViz Pro (5 licences)", 17_545, "monthly",
     "2026-03-01", "2026-12-01", "active"),
    ("sub-chartboard", "ent-fr", "sup-chartboard", "cat-software", "cc-fr-ops", "card-fr-farid", "ChartBoard (4 licences)", 12_000, "monthly",
     "2026-06-03", "2026-12-03", "active"),
    ("sub-telecom", "ent-fr", "sup-telecom", "cat-telecom", "cc-fr-ops", None, "Forfaits mobiles et fibre", 26_399, "monthly",
     "2024-02-02", "2026-12-02", "active"),
    ("sub-veille", "ent-fr", "sup-delta", "cat-legal", "cc-fr-adm", None, "Veille juridique", 96_000, "yearly", "2025-01-15", "2027-01-15", "active"),
    ("sub-old", "ent-be", "sup-dataviz", "cat-software", "cc-be-it", None, "Module export DataViz (résilié)", 3_630, "monthly",
     "2025-05-01", "2026-12-01", "cancelled"),
]

# (id, entité, type, gravité, titre, description, factures, transactions, abonnements, économie, créée le, statut, décidée le, par)
INSIGHTS = [
    ("ins-001", "ent-be", "anomaly", "critical", "Achat par carte inhabituel sans facture",
     "Paiement de 1 299,00 € chez TechStore Online avec la carte de Chloé Dubois, sans facture associée et nettement supérieur "
     "aux dépenses habituelles de cette carte.", [], ["tx-be-103"], [], None, "2026-11-11T06:00:00Z", "open", None, None),
    ("ins-002", "ent-be", "duplicate", "warning", "Doublon potentiel : TR-7741 et TR-7741-B",
     "Deux factures Transports Rapides de 459,80 € TTC, même libellé, émises à deux jours d’intervalle.",
     ["inv-009", "inv-010"], [], [], None, "2026-11-09T06:00:00Z", "open", None, None),
    ("ins-003", "ent-fr", "price_increase", "info", "Hausse de prix de la fibre TéléLink (+16,67 %)",
     "La ligne « Fibre bureau » passe de 59,99 € HT (octobre) à 69,99 € HT (novembre).",
     ["inv-004", "inv-011"], [], [], None, "2026-11-03T06:00:00Z", "open", None, None),
    ("ins-004", None, "redundant_subscription", "warning", "Deux outils de visualisation de données",
     "DataViz Pro (Belgique) et ChartBoard (France) couvrent le même besoin. Conserver un seul outil économiserait environ 1 440 € par an.",
     [], [], ["sub-dataviz", "sub-chartboard"], 144_000, "2026-11-05T06:00:00Z", "open", None, None),
    ("ins-005", "ent-fr", "optimization", "info", "Regrouper les forfaits mobiles",
     "Une offre groupée pour 6 lignes réduirait la facture télécom d’environ 15 € par mois.",
     [], [], ["sub-telecom"], 18_000, "2026-10-20T06:00:00Z", "dismissed", "2026-10-22T14:00:00Z", "usr-alice"),
    ("ins-006", "ent-fr", "anomaly", "warning", "Écart de montant sur le paiement du Cabinet Delta",
     "Le virement de 1 720,00 € ne correspond pas exactement à la facture DELTA-2026-311 de 1 728,00 €.",
     ["inv-005"], ["tx-fr-004"], [], None, "2026-11-06T06:00:00Z", "open", None, None),
]


def _ai_usage_rows() -> list[AIUsage]:
    """Consommation IA déterministe du 1er octobre au 20 novembre 2026 (même formule que le frontend)."""
    rows = []

    def usage(day: date, feature: str, user_id: str, input_tokens: int) -> AIUsage:
        output_tokens = input_tokens // 4
        return AIUsage(
            id=f"aiu-{day.isoformat()}-{feature}",
            organization_id=ORG,
            user_id=user_id,
            feature=feature,
            mode="seed",
            model="demo",
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_cents=indicative_cost_cents(input_tokens + output_tokens),
            status="success",
            created_at=datetime(day.year, day.month, day.day, 12, tzinfo=UTC),
        )

    for n in range(51):
        day = date(2026, 10, 1) + timedelta(days=n)
        rows.append(usage(day, "invoice_extraction", "usr-bruno", 2_000 + ((n * 37) % 11) * 400))
        rows.append(usage(day, "reconciliation_suggestion", "usr-bruno", 800 + ((n * 53) % 7) * 150))
        if n % 7 == 0:
            rows.append(usage(day, "insight_generation", "usr-alice", 6_000 + (n % 3) * 1_000))
    return rows


def seed_demo(db: Session) -> dict:
    """Crée le jeu de démo s'il n'existe pas encore (idempotent)."""
    if db.get(Organization, ORG) is not None:
        return {"organization_id": ORG, "created": False}

    password = hash_password(get_settings().demo_password)
    db.add(Organization(id=ORG, name="Groupe Lumen (démo)", plan_id="plan-pro", created_at=_dt("2025-01-10T08:00:00Z")))
    db.flush()
    db.add_all(
        [
            Entity(id="ent-be", organization_id=ORG, name="Lumen Belgium SRL", country="BE", vat_number="BE0000.000.001",
                   registration_number="0000.000.001", currency="EUR"),
            Entity(id="ent-fr", organization_id=ORG, name="Lumen France SAS", country="FR", vat_number="FR00000000001",
                   registration_number="000 000 001", currency="EUR"),
        ]
    )
    db.flush()
    for uid, first, last, email, role, entities, job in USERS:
        db.add(
            User(
                id=uid, organization_id=ORG, first_name=first, last_name=last, email=email, role=role, job_title=job,
                active=True, password_hash=password, memberships=[UserEntity(entity_id=e) for e in entities],
            )
        )
    db.add_all(Supplier(id=i, organization_id=ORG, name=n, country=c, vat_number=v, category=cat) for i, n, c, v, cat in SUPPLIERS)
    db.add_all(Category(id=i, organization_id=ORG, code=code, name=n) for i, code, n in CATEGORIES)
    db.add_all(
        CostCenter(id=i, organization_id=ORG, entity_id=e, type=t, code=code, name=n, active=a) for i, e, t, code, n, a in COST_CENTERS
    )
    db.flush()
    db.add_all(
        Card(id=i, organization_id=ORG, entity_id=e, holder_user_id=h, label=lbl, last4=l4, network=net, status=st,
             monthly_limit_cents=lim, expires_at=exp)
        for i, e, h, lbl, l4, net, st, lim, exp in CARDS
    )
    db.add_all(
        [
            BankAccount(id="ba-be-1", organization_id=ORG, entity_id="ent-be", name="Compte courant", bank_name="Banque Fictive Belgique",
                        iban_masked="BE•• •••• •••• 0001", currency="EUR"),
            BankAccount(id="ba-fr-1", organization_id=ORG, entity_id="ent-fr", name="Compte principal", bank_name="Banque Imaginaire France",
                        iban_masked="FR76 •••• •••• •••• •••• •••• 001", currency="EUR"),
        ]
    )
    db.flush()
    db.add_all(
        [
            ImportBatch(id="batch-be-1", organization_id=ORG, entity_id="ent-be", bank_account_id="ba-be-1", file_name="releve-be-2026-11.csv",
                        imported_at=_dt("2026-11-19T08:00:00Z"), imported_by_user_id="usr-bruno", row_count=5),
            ImportBatch(id="batch-fr-1", organization_id=ORG, entity_id="ent-fr", bank_account_id="ba-fr-1", file_name="releve-fr-2026-11.csv",
                        imported_at=_dt("2026-11-19T08:05:00Z"), imported_by_user_id="usr-bruno", row_count=4),
        ]
    )
    db.flush()
    for tid, entity, day, label, counterparty, amount, direction, category, card in TRANSACTIONS:
        be = entity == "ent-be"
        db.add(
            Transaction(
                id=tid, organization_id=ORG, entity_id=entity, bank_account_id="ba-be-1" if be else "ba-fr-1", booking_date=_d(day),
                label=label, counterparty_name=counterparty, amount_cents=amount, direction=direction, currency="EUR",
                source="card" if card else "csv_import", card_id=card, category_id=category,
                category_provenance="recorded" if category else None,
                import_batch_id=None if card else ("batch-be-1" if be else "batch-fr-1"),
            )
        )
    db.flush()
    for position, (aid, tx, entity, cc, bp, amount) in enumerate(ALLOCATIONS):
        db.add(Allocation(id=aid, organization_id=ORG, transaction_id=tx, position=position, entity_id=entity, cost_center_id=cc,
                          percent_bp=bp, amount_cents=amount))

    for iid, entity, supplier, number, issued, due, status, category, provenance, lines, paid_at, reason in INVOICES:
        invoice_lines = [
            InvoiceLine(id=f"{iid}-l{n + 1}", position=n, description=desc, quantity=qty, unit_price_cents=price, vat_rate_bp=vat,
                        provenance=provenance, **compute_line(qty, price, vat))
            for n, (desc, qty, price, vat) in enumerate(lines)
        ]
        # Pas de vrai PDF pour le jeu de démo : métadonnées du document seulement (contenu vide).
        doc = Document(id=f"doc-{iid}", organization_id=ORG, file_name=f"{number}.pdf", size_bytes=48_000 + len(lines) * 6_000,
                       sha256="", content=None, uploaded_at=_dt(f"{issued}T10:00:00Z"))
        db.add(doc)
        db.add(
            Invoice(
                id=iid, organization_id=ORG, entity_id=entity, supplier_id=supplier, category_id=category, number=number,
                issue_date=_d(issued), due_date=_d(due), currency="EUR", status=status, provenance=provenance, lines=invoice_lines,
                total_excl_vat_cents=sum(ln.total_excl_vat_cents for ln in invoice_lines),
                vat_cents=sum(ln.vat_cents for ln in invoice_lines),
                total_incl_vat_cents=sum(ln.total_incl_vat_cents for ln in invoice_lines),
                paid_at=_d(paid_at) if paid_at else None, dispute_reason=reason, document_id=doc.id,
                created_at=_dt(f"{issued}T10:00:00Z"),
            )
        )
    db.flush()
    for rid, inv, tx, status, conf, reasons, diff, suggested, decided, rejection in RECONCILIATIONS:
        db.add(
            Reconciliation(
                id=rid, organization_id=ORG, invoice_id=inv, transaction_id=tx, status=status,
                origin="manual" if conf is None else "ai_suggestion", confidence_bp=conf, match_reasons=reasons,
                amount_difference_cents=diff, suggested_at=_dt(suggested), decided_at=_dt(decided) if decided else None,
                decided_by_user_id="usr-bruno" if decided else None, rejection_reason=rejection,
            )
        )
    db.add_all(
        Budget(id=i, organization_id=ORG, entity_id=e, category_id=c, cost_center_id=cc, label=lbl, month=m, amount_cents=a)
        for i, e, c, cc, lbl, m, a in BUDGETS
    )
    db.add_all(
        Subscription(id=i, organization_id=ORG, entity_id=e, supplier_id=s, category_id=c, cost_center_id=cc, card_id=card, name=n,
                     amount_cents=a, frequency=f, start_date=_d(start), next_renewal_date=_d(nxt), status=st)
        for i, e, s, c, cc, card, n, a, f, start, nxt, st in SUBSCRIPTIONS
    )
    db.flush()
    db.add_all(_ai_usage_rows())
    db.flush()
    for iid, entity, kind, severity, title, desc, invs, txs, subs, saving, created, status, decided, by in INSIGHTS:
        db.add(
            AIInsight(
                id=iid, organization_id=ORG, entity_id=entity, type=kind, severity=severity, title=title, description=desc,
                related_invoice_ids=invs, related_transaction_ids=txs, related_subscription_ids=subs, estimated_savings_cents=saving,
                status=status, created_at=_dt(created), decided_at=_dt(decided) if decided else None, decided_by_user_id=by,
                ai_model="demo",
            )
        )
    db.commit()
    return {"organization_id": ORG, "created": True}


def demo_accounts() -> list[tuple[str, str, str]]:
    return [(email, role, f"{first} {last}") for _, first, last, email, role, _, _ in USERS]


def is_seeded(db: Session) -> bool:
    return db.scalar(select(Organization.id).where(Organization.id == ORG)) is not None
