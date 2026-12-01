"""Tables « Finances » — PROPRIÉTÉ DU MEMBRE A."""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import JSON, Date, DateTime, Float, ForeignKey, Numeric, String, Text, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, IdMixin, TimestampMixin

Money = Numeric(12, 2)


class InvoiceStatus:
    PENDING_REVIEW = "pending_review"  # extraite par l'IA, attend un contrôle humain
    VALIDATED = "validated"
    REJECTED = "rejected"


class ReconciliationStatus:
    SUGGESTED = "suggested"  # proposé par le serveur, pas encore confirmé
    CONFIRMED = "confirmed"
    REJECTED = "rejected"


class Category(IdMixin, TimestampMixin, Base):
    __tablename__ = "categories"
    __table_args__ = (UniqueConstraint("organization_id", "name"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))


class Invoice(IdMixin, TimestampMixin, Base):
    __tablename__ = "invoices"
    __table_args__ = (UniqueConstraint("organization_id", "file_sha256"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    entity_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("entities.id", ondelete="RESTRICT"), index=True)
    uploaded_by_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    paid_with_card_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("cards.id", ondelete="SET NULL"))
    category_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("categories.id", ondelete="SET NULL"))

    status: Mapped[str] = mapped_column(String(20), default=InvoiceStatus.PENDING_REVIEW, index=True)
    supplier_name: Mapped[str | None] = mapped_column(String(200))
    invoice_number: Mapped[str | None] = mapped_column(String(100))
    invoice_date: Mapped[date | None] = mapped_column(Date)
    due_date: Mapped[date | None] = mapped_column(Date)
    currency: Mapped[str] = mapped_column(String(3), default="EUR")
    total_excl_tax: Mapped[Decimal | None] = mapped_column(Money)
    total_tax: Mapped[Decimal | None] = mapped_column(Money)
    total_incl_tax: Mapped[Decimal | None] = mapped_column(Money)

    file_name: Mapped[str] = mapped_column(String(255))
    file_sha256: Mapped[str] = mapped_column(String(64))
    source_text: Mapped[str | None] = mapped_column(Text)  # effacé après validation (minimisation RGPD)

    # Transparence IA : ce que l'IA a proposé, avec quel modèle, et ce que le serveur a signalé
    ai_raw: Mapped[dict | None] = mapped_column(JSON)
    ai_model: Mapped[str | None] = mapped_column(String(100))
    ai_confidence: Mapped[float | None] = mapped_column(Float)
    ai_warnings: Mapped[list | None] = mapped_column(JSON)

    validated_by_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    validated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    lines: Mapped[list["InvoiceLine"]] = relationship(back_populates="invoice", cascade="all, delete-orphan", order_by="InvoiceLine.position")
    allocations: Mapped[list["Allocation"]] = relationship(back_populates="invoice", cascade="all, delete-orphan")
    reconciliations: Mapped[list["Reconciliation"]] = relationship(back_populates="invoice", cascade="all, delete-orphan")


class InvoiceLine(IdMixin, Base):
    __tablename__ = "invoice_lines"

    invoice_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(default=0)
    description: Mapped[str] = mapped_column(String(500))
    quantity: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=Decimal("1"))
    unit_price: Mapped[Decimal] = mapped_column(Money)
    amount: Mapped[Decimal] = mapped_column(Money)  # recalculé par le serveur = quantité × prix unitaire
    tax_rate: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))

    invoice: Mapped[Invoice] = relationship(back_populates="lines")


class Transaction(IdMixin, TimestampMixin, Base):
    __tablename__ = "transactions"
    __table_args__ = (UniqueConstraint("organization_id", "dedupe_key"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    entity_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("entities.id", ondelete="RESTRICT"), index=True)
    card_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("cards.id", ondelete="SET NULL"))
    category_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("categories.id", ondelete="SET NULL"))

    booking_date: Mapped[date] = mapped_column(Date, index=True)
    amount: Mapped[Decimal] = mapped_column(Money)  # positif = dépense
    currency: Mapped[str] = mapped_column(String(3), default="EUR")
    merchant: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(String(500))
    dedupe_key: Mapped[str] = mapped_column(String(64))  # empêche d'importer deux fois la même ligne CSV

    reconciliations: Mapped[list["Reconciliation"]] = relationship(back_populates="transaction", cascade="all, delete-orphan")


class Reconciliation(IdMixin, TimestampMixin, Base):
    """Lien facture ↔ paiement. Reste une suggestion tant qu'un humain ne l'a pas confirmé."""

    __tablename__ = "reconciliations"
    __table_args__ = (UniqueConstraint("invoice_id", "transaction_id"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    invoice_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("invoices.id", ondelete="CASCADE"))
    transaction_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("transactions.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(20), default=ReconciliationStatus.SUGGESTED, index=True)
    score: Mapped[float] = mapped_column(Float)
    reasons: Mapped[list] = mapped_column(JSON, default=list)
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    invoice: Mapped[Invoice] = relationship(back_populates="reconciliations")
    transaction: Mapped[Transaction] = relationship(back_populates="reconciliations")


class Allocation(IdMixin, TimestampMixin, Base):
    """Imputation analytique d'une facture. Ne crée jamais de seconde dépense :
    la somme des allocations d'une facture = son total TTC."""

    __tablename__ = "allocations"

    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    invoice_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    entity_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("entities.id", ondelete="SET NULL"))
    cost_center_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("cost_centers.id", ondelete="SET NULL"))
    percentage: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    amount: Mapped[Decimal] = mapped_column(Money)
    note: Mapped[str | None] = mapped_column(String(300))

    invoice: Mapped[Invoice] = relationship(back_populates="allocations")
