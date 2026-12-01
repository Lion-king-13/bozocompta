"""Journal des appels IA (tokens, coût) et analyses IA enregistrées."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import JSON, BigInteger, DateTime, ForeignKey, Integer, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, Id, IdMixin, TimestampMixin


class AiFeature:
    INVOICE_EXTRACTION = "invoice_extraction"
    RECONCILIATION_SUGGESTION = "reconciliation_suggestion"
    INSIGHT_GENERATION = "insight_generation"


class AIUsage(IdMixin, TimestampMixin, Base):
    """Une ligne par appel au modèle. Seuls les appels RÉUSSIS (status=success) comptent dans le quota."""

    __tablename__ = "ai_usage"

    organization_id: Mapped[str] = mapped_column(Id, ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str | None] = mapped_column(Id, ForeignKey("users.id", ondelete="SET NULL"))
    feature: Mapped[str] = mapped_column(String(50))
    mode: Mapped[str] = mapped_column(String(10))  # live | mock | seed
    model: Mapped[str] = mapped_column(String(100))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), default=Decimal("0"))  # coût réel OpenRouter
    cost_cents: Mapped[int] = mapped_column(Integer, default=0)  # coût indicatif affiché (tarif de l'offre)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20))  # success | error | simulated_error
    error_code: Mapped[str | None] = mapped_column(String(50))


class InsightType:
    ANOMALY = "anomaly"
    DUPLICATE = "duplicate"
    PRICE_INCREASE = "price_increase"
    REDUNDANT_SUBSCRIPTION = "redundant_subscription"
    OPTIMIZATION = "optimization"


class AIInsight(IdMixin, TimestampMixin, Base):
    """Analyse IA enregistrée. L'IA suggère, l'humain décide (open → dismissed | resolved)."""

    __tablename__ = "ai_insights"

    organization_id: Mapped[str] = mapped_column(Id, ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    entity_id: Mapped[str | None] = mapped_column(Id, ForeignKey("entities.id", ondelete="CASCADE"))
    type: Mapped[str] = mapped_column(String(30))
    severity: Mapped[str] = mapped_column(String(10))  # info | warning | critical
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    related_invoice_ids: Mapped[list] = mapped_column(JSON, default=list)
    related_transaction_ids: Mapped[list] = mapped_column(JSON, default=list)
    related_subscription_ids: Mapped[list] = mapped_column(JSON, default=list)
    estimated_savings_cents: Mapped[int | None] = mapped_column(BigInteger)  # annuelle
    status: Mapped[str] = mapped_column(String(20), default="open")
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by_user_id: Mapped[str | None] = mapped_column(Id, ForeignKey("users.id", ondelete="SET NULL"))
    ai_model: Mapped[str | None] = mapped_column(String(100))
    ai_usage_id: Mapped[str | None] = mapped_column(Id, ForeignKey("ai_usage.id", ondelete="SET NULL"))
