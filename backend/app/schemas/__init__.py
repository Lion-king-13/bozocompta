"""Schémas JSON de l'API = contrat du frontend (docs/partie-b/CONTRATS_API.md, frontend/src/domain/*).

- clés en camelCase (alias), noms Python en snake_case ;
- montants en centimes entiers (`…Cents`), pourcentages et taux en points de base (`…Bp`) ;
- dates `AAAA-MM-JJ`, horodatages ISO 8601 UTC (`2026-11-20T09:00:00Z`).
"""

from datetime import UTC, date, datetime
from typing import Annotated, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, PlainSerializer
from pydantic.alias_generators import to_camel


def _iso_z(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


UtcDateTime = Annotated[datetime, PlainSerializer(_iso_z, return_type=str)]
Provenance = Literal["ai_extracted", "ai_suggested", "user_corrected", "validated", "recorded"]
T = TypeVar("T")


class CamelModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, from_attributes=True)


class Page(CamelModel, Generic[T]):
    items: list[T]
    total: int
    page: int
    page_size: int


def paginate(items: list, page: int | None, page_size: int | None) -> dict:
    size = max(1, min(page_size or 25, 200))
    number = max(1, page or 1)
    return {"items": items[(number - 1) * size : number * size], "total": len(items), "page": number, "page_size": size}


# ---------- Authentification, organisation, utilisateurs ----------


class UserOut(CamelModel):
    id: str
    organization_id: str
    first_name: str
    last_name: str
    email: str
    role: Literal["admin", "finance", "manager", "member"]
    entity_ids: list[str]
    job_title: str
    active: bool


class SessionOut(CamelModel):
    token: str
    user: UserOut
    expires_at: UtcDateTime


class LoginIn(CamelModel):
    email: str
    password: str


class SignUpIn(CamelModel):
    first_name: str
    last_name: str
    email: str
    password: str


class OrganizationOut(CamelModel):
    id: str
    name: str
    plan_id: str
    created_at: UtcDateTime


class EntityOut(CamelModel):
    id: str
    organization_id: str
    name: str
    country: str
    vat_number: str
    registration_number: str
    currency: str


class SupplierOut(CamelModel):
    id: str
    organization_id: str
    name: str
    country: str
    vat_number: str | None
    category: str


class CategoryOut(CamelModel):
    id: str
    organization_id: str
    code: str
    name: str


class CategoryIn(CamelModel):
    code: str
    name: str


class CostCenterOut(CamelModel):
    id: str
    entity_id: str
    type: Literal["department", "project"]
    code: str
    name: str
    active: bool


class CostCenterIn(CamelModel):
    entity_id: str
    type: Literal["department", "project"]
    code: str
    name: str
    active: bool = True


class CardOut(CamelModel):
    id: str
    entity_id: str
    holder_user_id: str
    label: str
    last4: str
    network: Literal["visa", "mastercard"]
    status: Literal["active", "blocked", "expired"]
    monthly_limit_cents: int
    expires_at: str


class CardIn(CamelModel):
    entity_id: str
    holder_user_id: str
    label: str
    last4: str
    network: Literal["visa", "mastercard"]
    status: Literal["active", "blocked", "expired"]
    monthly_limit_cents: int
    expires_at: str


# ---------- Banque et transactions ----------


class BankAccountOut(CamelModel):
    id: str
    entity_id: str
    name: str
    bank_name: str
    iban_masked: str
    currency: str


class ImportBatchOut(CamelModel):
    id: str
    entity_id: str
    bank_account_id: str
    file_name: str
    imported_at: UtcDateTime
    imported_by_user_id: str | None
    row_count: int


class TransactionOut(CamelModel):
    id: str
    entity_id: str
    bank_account_id: str
    booking_date: date
    label: str
    counterparty_name: str
    amount_cents: int
    direction: Literal["debit", "credit"]
    currency: str
    source: Literal["csv_import", "card"]
    card_id: str | None
    category_id: str | None
    category_provenance: Provenance | None
    import_batch_id: str | None


class ImputationOut(CamelModel):
    entity_id: str
    cost_center_id: str | None
    percent_bp: int
    amount_cents: int
    implicit: bool


class TransactionViewOut(TransactionOut):
    imputations: list[ImputationOut]
    reconciliation_status: Literal["unmatched", "suggested", "matched"]
    missing_receipt: bool


class TransactionPatchIn(CamelModel):
    category_id: str | None


class CsvPreviewRowOut(CamelModel):
    line: int
    booking_date: date
    label: str
    counterparty_name: str
    amount_cents: int
    direction: Literal["debit", "credit"]
    category_code: str | None
    duplicate: bool = False


class CsvPreviewOut(CamelModel):
    file_name: str
    rows: list[CsvPreviewRowOut]


class CsvImportResultOut(CamelModel):
    batch: ImportBatchOut
    transactions: list[TransactionOut]
    skipped_duplicates: list[CsvPreviewRowOut]


# ---------- Factures ----------


class InvoiceLineOut(CamelModel):
    id: str
    description: str
    quantity: int
    unit_price_cents: int
    vat_rate_bp: int
    total_excl_vat_cents: int
    vat_cents: int
    total_incl_vat_cents: int
    provenance: Provenance


class SourceDocumentOut(CamelModel):
    file_name: str
    url: str
    size_bytes: int
    uploaded_at: UtcDateTime


class InvoiceOut(CamelModel):
    id: str
    organization_id: str
    entity_id: str
    supplier_id: str
    category_id: str | None
    number: str
    issue_date: date
    due_date: date
    currency: str
    status: Literal["to_review", "approved", "paid", "disputed", "cancelled"]
    lines: list[InvoiceLineOut]
    total_excl_vat_cents: int
    vat_cents: int
    total_incl_vat_cents: int
    provenance: Provenance
    paid_at: date | None
    dispute_reason: str | None
    source_document: SourceDocumentOut | None
    created_at: UtcDateTime


class InvoiceLineIn(CamelModel):
    description: str
    quantity: int
    unit_price_cents: int
    vat_rate_bp: int


class InvoiceIn(CamelModel):
    entity_id: str
    supplier_id: str
    category_id: str | None = None
    number: str
    issue_date: date
    due_date: date
    lines: list[InvoiceLineIn]


class ExtractedField(CamelModel, Generic[T]):
    value: T | None
    provenance: Provenance
    confidence_bp: int | None


class DraftLineOut(CamelModel):
    description: ExtractedField[str]
    total_excl_vat_cents: ExtractedField[int]


class InvoiceDraftOut(CamelModel):
    id: str
    file_name: str
    supplier_name: ExtractedField[str]
    supplier_id: ExtractedField[str]
    number: ExtractedField[str]
    issue_date: ExtractedField[str]
    due_date: ExtractedField[str]
    total_excl_vat_cents: ExtractedField[int]
    vat_cents: ExtractedField[int]
    total_incl_vat_cents: ExtractedField[int]
    category_id: ExtractedField[str]
    lines: list[DraftLineOut]
    tokens_used: int
    simulated: bool


class ReasonIn(CamelModel):
    reason: str | None = None


# ---------- Rapprochements et allocations ----------


class ReconciliationOut(CamelModel):
    id: str
    invoice_id: str
    transaction_id: str
    status: Literal["suggested", "confirmed", "rejected"]
    origin: Literal["ai_suggestion", "manual"]
    confidence_bp: int | None
    match_reasons: list[str]
    amount_difference_cents: int
    suggested_at: UtcDateTime
    decided_at: UtcDateTime | None
    decided_by_user_id: str | None
    rejection_reason: str | None


class ManualReconciliationIn(CamelModel):
    invoice_id: str
    transaction_id: str


class AllocationOut(CamelModel):
    id: str
    transaction_id: str
    entity_id: str
    cost_center_id: str | None
    percent_bp: int
    amount_cents: int


class AllocationInputIn(CamelModel):
    entity_id: str
    cost_center_id: str | None = None
    percent_bp: int


class AllocationsIn(CamelModel):
    allocations: list[AllocationInputIn]


# ---------- Budgets, abonnements, échéances ----------


class BudgetOut(CamelModel):
    id: str
    entity_id: str
    category_id: str | None
    cost_center_id: str | None
    label: str
    month: str
    amount_cents: int


class BudgetIn(CamelModel):
    entity_id: str
    category_id: str | None = None
    cost_center_id: str | None = None
    label: str
    month: str
    amount_cents: int


class BudgetStatusOut(CamelModel):
    budget: BudgetOut
    consumed_cents: int
    remaining_cents: int
    consumed_bp: int
    over_budget: bool


class ImputedLineOut(CamelModel):
    transaction_id: str
    booking_date: date
    paying_entity_id: str
    entity_id: str
    cost_center_id: str | None
    category_id: str | None
    card_id: str | None
    user_id: str | None
    amount_cents: int
    implicit: bool


class BudgetConsumptionLineOut(ImputedLineOut):
    label: str
    counterparty_name: str


class BudgetDetailOut(CamelModel):
    status: BudgetStatusOut
    lines: list[BudgetConsumptionLineOut]


class SubscriptionOut(CamelModel):
    id: str
    entity_id: str
    supplier_id: str
    category_id: str | None
    cost_center_id: str | None
    card_id: str | None
    name: str
    amount_cents: int
    frequency: Literal["monthly", "quarterly", "yearly"]
    start_date: date
    next_renewal_date: date
    status: Literal["active", "cancelled"]


class DueItemOut(CamelModel):
    kind: Literal["subscription_renewal", "invoice_due"]
    source_id: str
    entity_id: str
    label: str
    due_date: date
    amount_cents: int
    overdue: bool


# ---------- IA ----------


class AiInsightOut(CamelModel):
    id: str
    organization_id: str
    entity_id: str | None
    type: Literal["anomaly", "duplicate", "price_increase", "redundant_subscription", "optimization"]
    severity: Literal["info", "warning", "critical"]
    title: str
    description: str
    related_invoice_ids: list[str]
    related_transaction_ids: list[str]
    related_subscription_ids: list[str]
    estimated_savings_cents: int | None
    status: Literal["open", "dismissed", "resolved"]
    created_at: UtcDateTime
    decided_at: UtcDateTime | None
    decided_by_user_id: str | None


class AiUsageRecordOut(CamelModel):
    id: str
    organization_id: str
    user_id: str
    feature: Literal["invoice_extraction", "reconciliation_suggestion", "insight_generation"]
    date: date
    input_tokens: int
    output_tokens: int
    cost_cents: int


class AiUsageByFeature(CamelModel):
    feature: str
    tokens: int
    cost_cents: int


class AiUsageSummaryOut(CamelModel):
    period_start: date
    period_end: date
    total_tokens: int
    included_tokens: int
    quota_used_bp: int
    quota_exceeded: bool
    total_cost_cents: int
    by_feature: list[AiUsageByFeature]


# ---------- Tableau de bord ----------


class DateRangeOut(CamelModel):
    start: date
    end: date


class SpendBreakdownItem(CamelModel):
    key: str | None
    amount_cents: int


class SpendReportOut(CamelModel):
    period: DateRangeOut
    entity_id: str | None
    imputed_total_cents: int
    paid_total_cents: int
    transaction_count: int
    imputed_by_entity: list[SpendBreakdownItem]
    paid_by_entity: list[SpendBreakdownItem]
    by_cost_center: list[SpendBreakdownItem]
    by_category: list[SpendBreakdownItem]
    by_user: list[SpendBreakdownItem]
    by_card: list[SpendBreakdownItem]
    by_month: list[SpendBreakdownItem]


class DashboardSummaryOut(CamelModel):
    period: DateRangeOut
    entity_id: str | None
    spend: SpendReportOut
    to_pay_invoice_count: int
    to_pay_cents: int
    invoices_to_review_count: int
    bank_inflows_cents: int
    missing_receipt_count: int
    missing_receipt_cents: int
    pending_reconciliation_count: int
    budgets: list[BudgetStatusOut]
    upcoming_dues: list[DueItemOut]
    open_insight_count: int
    ai_usage: AiUsageSummaryOut


# ---------- Confidentialité ----------


class DataExportOut(CamelModel):
    id: str
    requested_at: UtcDateTime
    requested_by_user_id: str
    file_name: str
    content: str


class DeletionRequestIn(CamelModel):
    scope: Literal["my_account", "organization"]


class DeletionRequestOut(CamelModel):
    id: str
    scope: Literal["my_account", "organization"]
    status: Literal["pending", "completed", "cancelled"]
    requested_at: UtcDateTime
    requested_by_user_id: str
