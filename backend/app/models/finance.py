"""Factures, transactions, rapprochements, allocations, budgets, abonnements.

Conventions (contrat frontend) : montants en CENTIMES entiers, pourcentages et taux en POINTS DE BASE
(1 % = 100), EUR uniquement, montants positifs (le sens d'une transaction est dans `direction`).
"""

from datetime import date, datetime

from sqlalchemy import JSON, BigInteger, Date, DateTime, ForeignKey, Integer, LargeBinary, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, Id, IdMixin, TimestampMixin


class InvoiceStatus:
    TO_REVIEW = "to_review"
    APPROVED = "approved"
    PAID = "paid"
    DISPUTED = "disputed"
    CANCELLED = "cancelled"
    UNPAID = (TO_REVIEW, APPROVED, DISPUTED)


class ReconciliationStatus:
    SUGGESTED = "suggested"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"


class Document(IdMixin, Base):
    """PDF source d'une facture, servi uniquement à un utilisateur authentifié."""

    __tablename__ = "documents"

    organization_id: Mapped[str] = mapped_column(Id, ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    file_name: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(100), default="application/pdf")
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    content: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    uploaded_by_user_id: Mapped[str | None] = mapped_column(Id, ForeignKey("users.id", ondelete="SET NULL"))


class Invoice(IdMixin, TimestampMixin, Base):
    __tablename__ = "invoices"

    organization_id: Mapped[str] = mapped_column(Id, ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    entity_id: Mapped[str] = mapped_column(Id, ForeignKey("entities.id", ondelete="RESTRICT"), index=True)
    supplier_id: Mapped[str] = mapped_column(Id, ForeignKey("suppliers.id", ondelete="RESTRICT"))
    category_id: Mapped[str | None] = mapped_column(Id, ForeignKey("categories.id", ondelete="SET NULL"))
    number: Mapped[str] = mapped_column(String(100))
    issue_date: Mapped[date] = mapped_column(Date)
    due_date: Mapped[date] = mapped_column(Date)
    currency: Mapped[str] = mapped_column(String(3), default="EUR")
    status: Mapped[str] = mapped_column(String(20), default=InvoiceStatus.APPROVED, index=True)
    total_excl_vat_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    vat_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    total_incl_vat_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    provenance: Mapped[str] = mapped_column(String(20), default="recorded")
    paid_at: Mapped[date | None] = mapped_column(Date)
    dispute_reason: Mapped[str | None] = mapped_column(Text)
    document_id: Mapped[str | None] = mapped_column(Id, ForeignKey("documents.id", ondelete="SET NULL"))

    lines: Mapped[list["InvoiceLine"]] = relationship(
        back_populates="invoice", cascade="all, delete-orphan", order_by="InvoiceLine.position", lazy="selectin"
    )
    document: Mapped[Document | None] = relationship(lazy="selectin")


class InvoiceLine(IdMixin, Base):
    __tablename__ = "invoice_lines"

    invoice_id: Mapped[str] = mapped_column(Id, ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    description: Mapped[str] = mapped_column(String(500))
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    unit_price_cents: Mapped[int] = mapped_column(BigInteger)
    vat_rate_bp: Mapped[int] = mapped_column(Integer)
    total_excl_vat_cents: Mapped[int] = mapped_column(BigInteger)
    vat_cents: Mapped[int] = mapped_column(BigInteger)
    total_incl_vat_cents: Mapped[int] = mapped_column(BigInteger)
    provenance: Mapped[str] = mapped_column(String(20))

    invoice: Mapped[Invoice] = relationship(back_populates="lines")


class InvoiceDraft(IdMixin, TimestampMixin, Base):
    """Brouillon extrait par l'IA d'un PDF, en attente de relecture humaine (rien n'est encore une facture)."""

    __tablename__ = "invoice_drafts"

    organization_id: Mapped[str] = mapped_column(Id, ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str | None] = mapped_column(Id, ForeignKey("users.id", ondelete="SET NULL"))
    document_id: Mapped[str | None] = mapped_column(Id, ForeignKey("documents.id", ondelete="SET NULL"))
    payload: Mapped[dict] = mapped_column(JSON)  # InvoiceDraft tel que renvoyé au frontend
    ai_model: Mapped[str | None] = mapped_column(String(100))
    ai_warnings: Mapped[list | None] = mapped_column(JSON)


class ImportBatch(IdMixin, Base):
    __tablename__ = "import_batches"

    organization_id: Mapped[str] = mapped_column(Id, ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    entity_id: Mapped[str] = mapped_column(Id, ForeignKey("entities.id", ondelete="CASCADE"))
    bank_account_id: Mapped[str] = mapped_column(Id, ForeignKey("bank_accounts.id", ondelete="CASCADE"))
    file_name: Mapped[str] = mapped_column(String(255))
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    imported_by_user_id: Mapped[str | None] = mapped_column(Id, ForeignKey("users.id", ondelete="SET NULL"))
    row_count: Mapped[int] = mapped_column(Integer, default=0)


class Transaction(IdMixin, Base):
    """Transaction bancaire = UNITÉ DE DÉPENSE (débits). Montant toujours positif + sens."""

    __tablename__ = "transactions"

    organization_id: Mapped[str] = mapped_column(Id, ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    entity_id: Mapped[str] = mapped_column(Id, ForeignKey("entities.id", ondelete="RESTRICT"), index=True)  # payeuse
    bank_account_id: Mapped[str] = mapped_column(Id, ForeignKey("bank_accounts.id", ondelete="RESTRICT"))
    booking_date: Mapped[date] = mapped_column(Date, index=True)
    label: Mapped[str] = mapped_column(String(300))
    counterparty_name: Mapped[str] = mapped_column(String(200), default="")
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    direction: Mapped[str] = mapped_column(String(10))  # debit | credit
    currency: Mapped[str] = mapped_column(String(3), default="EUR")
    source: Mapped[str] = mapped_column(String(20))  # csv_import | card
    card_id: Mapped[str | None] = mapped_column(Id, ForeignKey("cards.id", ondelete="SET NULL"))
    category_id: Mapped[str | None] = mapped_column(Id, ForeignKey("categories.id", ondelete="SET NULL"))
    category_provenance: Mapped[str | None] = mapped_column(String(20))
    import_batch_id: Mapped[str | None] = mapped_column(Id, ForeignKey("import_batches.id", ondelete="SET NULL"))


class Reconciliation(IdMixin, Base):
    """Lien facture ↔ transaction. Aucun effet sur les totaux de dépenses."""

    __tablename__ = "reconciliations"

    organization_id: Mapped[str] = mapped_column(Id, ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    invoice_id: Mapped[str] = mapped_column(Id, ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    transaction_id: Mapped[str] = mapped_column(Id, ForeignKey("transactions.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(20), default=ReconciliationStatus.SUGGESTED, index=True)
    origin: Mapped[str] = mapped_column(String(20))  # ai_suggestion | manual
    confidence_bp: Mapped[int | None] = mapped_column(Integer)
    match_reasons: Mapped[list] = mapped_column(JSON, default=list)
    amount_difference_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    suggested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by_user_id: Mapped[str | None] = mapped_column(Id, ForeignKey("users.id", ondelete="SET NULL"))
    rejection_reason: Mapped[str | None] = mapped_column(Text)


class Allocation(IdMixin, Base):
    """Ventilation analytique d'une TRANSACTION de débit (cible = entité + centre de coûts facultatif)."""

    __tablename__ = "allocations"

    organization_id: Mapped[str] = mapped_column(Id, ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    transaction_id: Mapped[str] = mapped_column(Id, ForeignKey("transactions.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    entity_id: Mapped[str] = mapped_column(Id, ForeignKey("entities.id", ondelete="CASCADE"))
    cost_center_id: Mapped[str | None] = mapped_column(Id, ForeignKey("cost_centers.id", ondelete="SET NULL"))
    percent_bp: Mapped[int] = mapped_column(Integer)
    amount_cents: Mapped[int] = mapped_column(BigInteger)


class Budget(IdMixin, Base):
    """Budget MENSUEL d'une entité (éventuellement d'une catégorie et/ou d'un centre de coûts)."""

    __tablename__ = "budgets"

    organization_id: Mapped[str] = mapped_column(Id, ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    entity_id: Mapped[str] = mapped_column(Id, ForeignKey("entities.id", ondelete="CASCADE"))
    category_id: Mapped[str | None] = mapped_column(Id, ForeignKey("categories.id", ondelete="SET NULL"))
    cost_center_id: Mapped[str | None] = mapped_column(Id, ForeignKey("cost_centers.id", ondelete="SET NULL"))
    label: Mapped[str] = mapped_column(String(200))
    month: Mapped[str] = mapped_column(String(7), index=True)  # AAAA-MM
    amount_cents: Mapped[int] = mapped_column(BigInteger)


class Subscription(IdMixin, Base):
    """Abonnement FOURNISSEUR récurrent (à ne pas confondre avec l'offre CashLens)."""

    __tablename__ = "subscriptions"

    organization_id: Mapped[str] = mapped_column(Id, ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    entity_id: Mapped[str] = mapped_column(Id, ForeignKey("entities.id", ondelete="CASCADE"))
    supplier_id: Mapped[str] = mapped_column(Id, ForeignKey("suppliers.id", ondelete="CASCADE"))
    category_id: Mapped[str | None] = mapped_column(Id, ForeignKey("categories.id", ondelete="SET NULL"))
    cost_center_id: Mapped[str | None] = mapped_column(Id, ForeignKey("cost_centers.id", ondelete="SET NULL"))
    card_id: Mapped[str | None] = mapped_column(Id, ForeignKey("cards.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(200))
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    frequency: Mapped[str] = mapped_column(String(20))  # monthly | quarterly | yearly
    start_date: Mapped[date] = mapped_column(Date)
    next_renewal_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | cancelled
