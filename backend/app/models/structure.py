"""Organisation, entités, utilisateurs, cartes, référentiels (fournisseurs, catégories, centres de coûts, comptes)."""

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, Id, IdMixin, TimestampMixin


class PlanId:
    ESSENTIEL = "plan-essentiel"
    PRO = "plan-pro"


class Role:
    ADMIN = "admin"
    FINANCE = "finance"
    MANAGER = "manager"
    MEMBER = "member"
    ALL = (ADMIN, FINANCE, MANAGER, MEMBER)


class Organization(IdMixin, TimestampMixin, Base):
    __tablename__ = "organizations"

    name: Mapped[str] = mapped_column(String(200))
    plan_id: Mapped[str] = mapped_column(String(30), default=PlanId.ESSENTIEL)


class Entity(IdMixin, Base):
    """Entité juridique (société) d'une organisation."""

    __tablename__ = "entities"

    organization_id: Mapped[str] = mapped_column(Id, ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    country: Mapped[str] = mapped_column(String(2))  # BE | FR
    vat_number: Mapped[str] = mapped_column(String(30), default="")
    registration_number: Mapped[str] = mapped_column(String(30), default="")
    currency: Mapped[str] = mapped_column(String(3), default="EUR")


class UserEntity(Base):
    """Un collaborateur peut appartenir à plusieurs entités."""

    __tablename__ = "user_entities"

    user_id: Mapped[str] = mapped_column(Id, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    entity_id: Mapped[str] = mapped_column(Id, ForeignKey("entities.id", ondelete="CASCADE"), primary_key=True)


class User(IdMixin, TimestampMixin, Base):
    __tablename__ = "users"

    organization_id: Mapped[str] = mapped_column(Id, ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    first_name: Mapped[str] = mapped_column(String(100))
    last_name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(320), unique=True)
    role: Mapped[str] = mapped_column(String(20), default=Role.MEMBER)
    job_title: Mapped[str] = mapped_column(String(200), default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    password_hash: Mapped[str | None] = mapped_column(String(200))

    memberships: Mapped[list[UserEntity]] = relationship(cascade="all, delete-orphan", lazy="selectin")

    @property
    def entity_ids(self) -> list[str]:
        return sorted(m.entity_id for m in self.memberships)


class AuthSession(IdMixin, TimestampMixin, Base):
    __tablename__ = "auth_sessions"

    user_id: Mapped[str] = mapped_column(Id, ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Card(IdMixin, Base):
    """Chaque carte relève d'UNE entité et d'UN collaborateur ; seuls les 4 derniers chiffres sont stockés."""

    __tablename__ = "cards"

    organization_id: Mapped[str] = mapped_column(Id, ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    entity_id: Mapped[str] = mapped_column(Id, ForeignKey("entities.id", ondelete="CASCADE"))
    holder_user_id: Mapped[str] = mapped_column(Id, ForeignKey("users.id", ondelete="CASCADE"))
    label: Mapped[str] = mapped_column(String(100))
    last4: Mapped[str] = mapped_column(String(4))
    network: Mapped[str] = mapped_column(String(20))  # visa | mastercard
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | blocked | expired
    monthly_limit_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    expires_at: Mapped[str] = mapped_column(String(7))  # AAAA-MM


class Supplier(IdMixin, Base):
    __tablename__ = "suppliers"

    organization_id: Mapped[str] = mapped_column(Id, ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    country: Mapped[str] = mapped_column(String(5), default="OTHER")  # BE | FR | OTHER
    vat_number: Mapped[str | None] = mapped_column(String(30))
    category: Mapped[str] = mapped_column(String(100), default="")


class Category(IdMixin, Base):
    __tablename__ = "categories"
    __table_args__ = (UniqueConstraint("organization_id", "code"),)

    organization_id: Mapped[str] = mapped_column(Id, ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    code: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(100))


class CostCenter(IdMixin, Base):
    """Département ou projet, rattaché à une entité (modèle unique des axes analytiques)."""

    __tablename__ = "cost_centers"

    organization_id: Mapped[str] = mapped_column(Id, ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    entity_id: Mapped[str] = mapped_column(Id, ForeignKey("entities.id", ondelete="CASCADE"))
    type: Mapped[str] = mapped_column(String(20))  # department | project
    code: Mapped[str] = mapped_column(String(30))
    name: Mapped[str] = mapped_column(String(200))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class BankAccount(IdMixin, Base):
    __tablename__ = "bank_accounts"

    organization_id: Mapped[str] = mapped_column(Id, ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    entity_id: Mapped[str] = mapped_column(Id, ForeignKey("entities.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(100))
    bank_name: Mapped[str] = mapped_column(String(100))
    iban_masked: Mapped[str] = mapped_column(String(50))
    currency: Mapped[str] = mapped_column(String(3), default="EUR")
