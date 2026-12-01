"""Contexte de la requête : qui appelle, pour quelle organisation.

⚠️ VERSION TEMPORAIRE (dev) : l'utilisateur est identifié par l'en-tête `X-User-Id`.
Le membre C remplacera `get_context` par la vraie authentification JWT.
Tant que la signature (RequestContext) reste la même, aucune route de A n'a besoin de changer.
"""

import uuid
from dataclasses import dataclass
from typing import Annotated, TypeVar

from fastapi import Depends, Header
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import AppError, NotFound
from app.models import Organization, User


@dataclass(frozen=True)
class RequestContext:
    user_id: uuid.UUID
    organization_id: uuid.UUID
    role: str
    plan: str


def get_context(
    db: Annotated[Session, Depends(get_db)],
    x_user_id: Annotated[str | None, Header()] = None,
) -> RequestContext:
    if not x_user_id:
        raise AppError("UNAUTHENTICATED", "Authentification requise.", 401)
    try:
        user = db.get(User, uuid.UUID(x_user_id))
    except ValueError:
        user = None
    if user is None:
        raise AppError("UNAUTHENTICATED", "Utilisateur inconnu.", 401)
    org = db.get(Organization, user.organization_id)
    return RequestContext(user_id=user.id, organization_id=org.id, role=user.role, plan=org.plan)


def get_simulated_error(x_simulate_error: Annotated[str | None, Header()] = None) -> str | None:
    """En-tête de démo `X-Simulate-Error` (O5). Ignoré si la simulation est désactivée."""
    return x_simulate_error


DB = Annotated[Session, Depends(get_db)]
Ctx = Annotated[RequestContext, Depends(get_context)]
SimulatedError = Annotated[str | None, Depends(get_simulated_error)]

T = TypeVar("T")


def get_owned(db: Session, model: type[T], obj_id: uuid.UUID, ctx: RequestContext, what: str = "Ressource") -> T:
    """Charge un objet de l'organisation courante. 404 si absent OU s'il appartient à une autre organisation
    (on ne révèle pas son existence : isolation des données)."""
    obj = db.get(model, obj_id)
    if obj is None or getattr(obj, "organization_id", None) != ctx.organization_id:
        raise NotFound(what)
    return obj
