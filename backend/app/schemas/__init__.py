"""Schémas d'entrée/sortie de l'API (contrat avec le frontend — visible sur /docs).

Les montants sont renvoyés en chaînes décimales ("3000.00") pour ne jamais perdre de centimes.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------- Catégories ----------


class CategoryIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class CategoryOut(ORM):
    id: uuid.UUID
    name: str


# ---------- Factures ----------


class InvoiceLineOut(ORM):
    id: uuid.UUID
    description: str
    quantity: Decimal
    unit_price: Decimal
    amount: Decimal
    tax_rate: Decimal | None


class AIWarning(BaseModel):
    code: str
    message: str


class InvoiceOut(ORM):
    id: uuid.UUID
    entity_id: uuid.UUID
    status: str
    supplier_name: str | None
    invoice_number: str | None
    invoice_date: date | None
    due_date: date | None
    currency: str
    total_excl_tax: Decimal | None
    total_tax: Decimal | None
    total_incl_tax: Decimal | None
    category_id: uuid.UUID | None
    paid_with_card_id: uuid.UUID | None
    file_name: str
    created_at: datetime
    validated_at: datetime | None
    # Transparence IA
    ai_generated: bool = True
    ai_model: str | None
    ai_confidence: float | None
    ai_warnings: list[AIWarning] | None
    lines: list[InvoiceLineOut]


class InvoiceSummary(ORM):
    id: uuid.UUID
    entity_id: uuid.UUID
    status: str
    supplier_name: str | None
    invoice_number: str | None
    invoice_date: date | None
    total_incl_tax: Decimal | None
    currency: str
    category_id: uuid.UUID | None
    ai_confidence: float | None
    created_at: datetime


class InvoiceLineIn(BaseModel):
    description: str = Field(min_length=1, max_length=500)
    quantity: Decimal = Field(default=Decimal("1"), gt=0)
    unit_price: Decimal
    tax_rate: Decimal | None = Field(default=None, ge=0, le=100)


class InvoiceCorrection(BaseModel):
    """Valeurs corrigées par l'utilisateur pendant la validation. Le serveur recalcule les totaux."""

    supplier_name: str | None = None
    invoice_number: str | None = None
    invoice_date: date | None = None
    due_date: date | None = None
    currency: str = "EUR"
    category_id: uuid.UUID | None = None
    lines: list[InvoiceLineIn] = []
    total_excl_tax: Decimal | None = None
    total_tax: Decimal | None = None
    total_incl_tax: Decimal | None = None


class ValidateIn(BaseModel):
    corrections: InvoiceCorrection | None = None


# ---------- Allocations ----------


class AllocationIn(BaseModel):
    entity_id: uuid.UUID | None = None
    cost_center_id: uuid.UUID | None = None
    percentage: Decimal = Field(gt=0, le=100)
    note: str | None = Field(default=None, max_length=300)


class AllocationsIn(BaseModel):
    items: list[AllocationIn]


class AllocationOut(ORM):
    id: uuid.UUID
    entity_id: uuid.UUID | None
    cost_center_id: uuid.UUID | None
    percentage: Decimal
    amount: Decimal
    note: str | None


# ---------- Transactions ----------


class TransactionOut(ORM):
    id: uuid.UUID
    entity_id: uuid.UUID
    card_id: uuid.UUID | None
    category_id: uuid.UUID | None
    booking_date: date
    amount: Decimal
    currency: str
    merchant: str
    description: str | None


class ImportReportOut(BaseModel):
    imported: int
    duplicates: int
    suggestions_created: int
    errors: list[dict]


# ---------- Rapprochements ----------


class ReconciliationOut(ORM):
    id: uuid.UUID
    invoice_id: uuid.UUID
    transaction_id: uuid.UUID
    status: str
    score: float
    reasons: list[str]
    decided_at: datetime | None
    invoice: InvoiceSummary
    transaction: TransactionOut


# ---------- IA ----------


class AIUsageRow(ORM):
    id: uuid.UUID
    feature: str
    mode: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    cost_usd: Decimal
    latency_ms: int
    status: str
    error_code: str | None
    created_at: datetime


class AIUsageSummary(BaseModel):
    plan: str
    period_start: datetime
    resets_at: datetime
    calls_used: int
    calls_limit: int
    tokens_used: int
    tokens_limit: int
    cost_usd: Decimal
    ai_mode: str
    model: str
    recent: list[AIUsageRow]


class InsightOut(ORM):
    id: uuid.UUID
    kind: str
    severity: str
    title: str
    explanation: str
    recommendation: str
    estimated_monthly_saving: Decimal | None
    related: dict
    status: str
    ai_generated: bool = True
    ai_model: str | None
    created_at: datetime


class InsightsRunOut(BaseModel):
    candidates: int
    ai_called: bool
    insights: list[InsightOut]


class InsightStatusIn(BaseModel):
    status: str = Field(pattern="^(open|dismissed|done)$")
