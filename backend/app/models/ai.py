"""Tables IA — PROPRIÉTÉ DU MEMBRE A. Journal des appels (coûts/tokens) et conseils enregistrés."""

import uuid
from decimal import Decimal

from sqlalchemy import JSON, ForeignKey, Integer, Numeric, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin


class AIUsage(IdMixin, TimestampMixin, Base):
    """Une ligne par appel au modèle (réussi ou non) : base du suivi coût/tokens et des quotas (O4)."""

    __tablename__ = "ai_usage"

    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    feature: Mapped[str] = mapped_column(String(50))  # invoice_extraction | spending_insights
    mode: Mapped[str] = mapped_column(String(10))  # live | mock
    model: Mapped[str] = mapped_column(String(100))
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), default=Decimal("0"))
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20))  # success | error | simulated_error
    error_code: Mapped[str | None] = mapped_column(String(50))


class InsightKind:
    DUPLICATE = "duplicate"
    PRICE_INCREASE = "price_increase"
    ANOMALY = "anomaly"
    REDUNDANT_SUBSCRIPTION = "redundant_subscription"
    ALL = (DUPLICATE, PRICE_INCREASE, ANOMALY, REDUNDANT_SUBSCRIPTION)


class AIInsight(IdMixin, TimestampMixin, Base):
    """Conseil d'optimisation enregistré (O1 : l'IA produit des données stockées)."""

    __tablename__ = "ai_insights"

    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(30))
    severity: Mapped[str] = mapped_column(String(10))  # info | warning | critical
    title: Mapped[str] = mapped_column(String(200))
    explanation: Mapped[str] = mapped_column(Text)
    recommendation: Mapped[str] = mapped_column(Text)
    estimated_monthly_saving: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    related: Mapped[dict] = mapped_column(JSON, default=dict)  # {"invoice_ids": [...], "transaction_ids": [...]}
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | dismissed | done
    ai_model: Mapped[str | None] = mapped_column(String(100))
    ai_usage_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("ai_usage.id", ondelete="SET NULL"))
