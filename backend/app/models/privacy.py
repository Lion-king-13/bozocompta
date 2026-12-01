"""RGPD : journal des exports et des demandes de suppression."""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, Id, IdMixin


class DataExport(IdMixin, Base):
    """Trace d'un export (le contenu est renvoyé une seule fois, il n'est pas conservé)."""

    __tablename__ = "data_exports"

    organization_id: Mapped[str] = mapped_column(Id, ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    requested_by_user_id: Mapped[str] = mapped_column(Id, ForeignKey("users.id", ondelete="CASCADE"))
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    file_name: Mapped[str] = mapped_column(String(255))


class DeletionRequest(IdMixin, Base):
    __tablename__ = "deletion_requests"

    organization_id: Mapped[str] = mapped_column(Id, ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    scope: Mapped[str] = mapped_column(String(20))  # my_account | organization
    status: Mapped[str] = mapped_column(String(20))  # pending | completed | cancelled
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    requested_by_user_id: Mapped[str] = mapped_column(Id, ForeignKey("users.id", ondelete="CASCADE"))
