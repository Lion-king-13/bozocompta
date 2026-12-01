import uuid
from datetime import datetime

from sqlalchemy import DateTime, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.core import clock

# Identifiants = chaînes opaques (contrat frontend). UUID pour les nouveaux objets,
# identifiants lisibles (« inv-001 », « ent-be »…) pour le jeu de démonstration.
Id = String(64)


def new_id() -> str:
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    pass


class IdMixin:
    id: Mapped[str] = mapped_column(Id, primary_key=True, default=new_id)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=clock.now)
