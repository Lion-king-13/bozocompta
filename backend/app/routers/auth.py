import re
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError, validation_error
from app.core.security import hash_password, hash_token, new_token, verify_password
from app.deps import DB, CurrentUser, bearer_token, get_auth_session
from app.models import AuthSession, Entity, Organization, PlanId, Role, User, UserEntity
from app.schemas import LoginIn, SessionOut, SignUpIn, UserOut

router = APIRouter(prefix="/auth", tags=["Authentification"])

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def open_session(db: Session, user: User) -> SessionOut:
    token = new_token()
    expires = datetime.now(UTC) + timedelta(hours=get_settings().session_hours)
    db.add(AuthSession(user_id=user.id, token_hash=hash_token(token), expires_at=expires))
    db.commit()
    return SessionOut(token=token, user=UserOut.model_validate(user), expires_at=expires)


@router.post("/login", response_model=SessionOut, summary="Connexion (e-mail + mot de passe)")
def login(body: LoginIn, db: DB):
    user = db.scalar(select(User).where(func.lower(User.email) == body.email.strip().lower()))
    if user is None or not user.active or not verify_password(body.password, user.password_hash):
        raise AppError("UNAUTHENTICATED", "E-mail ou mot de passe incorrect.", 401)
    return open_session(db, user)


@router.post("/signup", response_model=SessionOut, status_code=201, summary="Créer un compte")
def signup(body: SignUpIn, db: DB):
    """Le compte rejoint l'organisation de démonstration (SIGNUP_ORGANIZATION_ID) avec le rôle `member`,
    comme l'inscription du frontend. Si elle n'existe pas, une nouvelle organisation est créée (rôle `admin`)."""
    email = body.email.strip().lower()
    first, last = body.first_name.strip(), body.last_name.strip()
    if not _EMAIL.match(email):
        raise validation_error("email", "Adresse e-mail invalide.")
    if not first or not last:
        raise validation_error("lastName", "Nom et prénom requis.")
    min_length = get_settings().password_min_length
    if len(body.password) < min_length:
        raise validation_error("password", f"{min_length} caractères minimum.")
    if db.scalar(select(User.id).where(func.lower(User.email) == email)):
        raise validation_error("email", "Cet e-mail est déjà utilisé.")

    org = db.get(Organization, get_settings().signup_organization_id)
    if org is not None:
        role = Role.MEMBER
        entity_id = db.scalar(select(Entity.id).where(Entity.organization_id == org.id).order_by(Entity.id))
    else:
        org = Organization(name=f"Organisation de {first} {last}", plan_id=PlanId.ESSENTIEL)
        db.add(org)
        db.flush()
        entity = Entity(organization_id=org.id, name=f"Société de {first} {last}", country="BE")
        db.add(entity)
        db.flush()
        role, entity_id = Role.ADMIN, entity.id

    user = User(
        organization_id=org.id,
        first_name=first,
        last_name=last,
        email=email,
        role=role,
        job_title="",
        password_hash=hash_password(body.password),
    )
    if entity_id:
        user.memberships = [UserEntity(entity_id=entity_id)]
    db.add(user)
    db.flush()
    return open_session(db, user)


@router.get("/session", response_model=SessionOut, summary="Session courante (401 si expirée)")
def current_session(
    user: CurrentUser,
    session: Annotated[AuthSession, Depends(get_auth_session)],
    token: Annotated[str, Depends(bearer_token)],
):
    return SessionOut(token=token, user=UserOut.model_validate(user), expires_at=session.expires_at)


@router.post("/logout", status_code=204, summary="Déconnexion (supprime la session)")
def logout(db: DB, session: Annotated[AuthSession, Depends(get_auth_session)]):
    db.delete(session)
    db.commit()
    return Response(status_code=204)
