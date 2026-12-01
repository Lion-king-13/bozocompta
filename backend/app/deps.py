"""Dépendances communes des routes : base de données, utilisateur authentifié, contrôle d'accès.

Authentification : `Authorization: Bearer <jeton>` (jeton opaque délivré par /auth/login).
Le membre C (auth / infrastructure) peut remplacer `get_current_user` (ex. JWT) sans toucher aux routes,
tant qu'il renvoie un `User` actif.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, Header
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import hash_token
from app.models import AuthSession, Organization, User
from app.services.access import Access, unauthenticated


@dataclass(frozen=True)
class RequestContext:
    """Qui appelle, pour quelle organisation (utilisé par la passerelle IA)."""

    user_id: str
    organization_id: str
    role: str
    plan: str


def bearer_token(authorization: Annotated[str | None, Header()] = None) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise unauthenticated("Authentification requise.")
    return authorization[7:].strip()


def get_auth_session(
    db: Annotated[Session, Depends(get_db)],
    token: Annotated[str, Depends(bearer_token)],
) -> AuthSession:
    session = db.scalar(select(AuthSession).where(AuthSession.token_hash == hash_token(token)))
    if session is None:
        raise unauthenticated()
    expires = session.expires_at if session.expires_at.tzinfo else session.expires_at.replace(tzinfo=UTC)
    # Vraie heure (pas l'horloge de démo figée) : une session doit réellement expirer.
    if expires <= datetime.now(UTC):
        db.delete(session)
        db.commit()
        raise unauthenticated()
    return session


def get_current_user(
    db: Annotated[Session, Depends(get_db)],
    session: Annotated[AuthSession, Depends(get_auth_session)],
) -> User:
    user = db.get(User, session.user_id)
    if user is None or not user.active:
        raise unauthenticated()
    return user


def get_access(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> Access:
    org = db.get(Organization, user.organization_id)
    return Access(db, user, org.plan_id if org else "plan-essentiel")


def get_simulated_error(x_simulate_error: Annotated[str | None, Header()] = None) -> str | None:
    """En-tête de démo `X-Simulate-Error` : ai_timeout | ai_invalid_json | ai_quota (ignoré si désactivé)."""
    return x_simulate_error


def context_of(access: Access) -> RequestContext:
    return RequestContext(user_id=access.user_id, organization_id=access.org_id, role=access.role, plan=access.plan_id)


DB = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]
Acc = Annotated[Access, Depends(get_access)]
SimulatedError = Annotated[str | None, Depends(get_simulated_error)]
