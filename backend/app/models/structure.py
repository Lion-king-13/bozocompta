"""Tables « Structure » — PROPRIÉTÉ DU MEMBRE C.

Version minimale pour que la partie A (finances + IA) fonctionne et soit testable.
C peut enrichir ces modèles (auth, mots de passe, invitations…) sans casser A,
tant que les colonnes utilisées ici restent présentes.
"""

import uuid

from sqlalchemy import ForeignKey, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin


class Plan:
    FREE = "free"
    PRO = "pro"


class Organization(IdMixin, TimestampMixin, Base):
    __tablename__ = "organizations"

    name: Mapped[str] = mapped_column(String(200))
    plan: Mapped[str] = mapped_column(String(20), default=Plan.FREE)  # lu par les quotas IA


class Entity(IdMixin, TimestampMixin, Base):
    __tablename__ = "entities"

    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    country: Mapped[str] = mapped_column(String(2))  # BE, FR…
    currency: Mapped[str] = mapped_column(String(3), default="EUR")


class User(IdMixin, TimestampMixin, Base):
    __tablename__ = "users"

    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    email: Mapped[str] = mapped_column(String(320), unique=True)
    full_name: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(20), default="member")  # admin | manager | member


class Membership(IdMixin, Base):
    """Une personne peut appartenir à plusieurs entités."""

    __tablename__ = "memberships"
    __table_args__ = (UniqueConstraint("user_id", "entity_id"),)

    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    entity_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("entities.id", ondelete="CASCADE"))


class Card(IdMixin, TimestampMixin, Base):
    """Chaque carte relève d'une entité ; une personne peut en avoir plusieurs."""

    __tablename__ = "cards"

    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    entity_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("entities.id", ondelete="CASCADE"))
    holder_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    label: Mapped[str] = mapped_column(String(100))
    last4: Mapped[str] = mapped_column(String(4))


class CostCenter(IdMixin, TimestampMixin, Base):
    """Département, équipe ou projet sur lequel on impute une dépense."""

    __tablename__ = "cost_centers"

    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    entity_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("entities.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(20), default="project")  # department | team | project
