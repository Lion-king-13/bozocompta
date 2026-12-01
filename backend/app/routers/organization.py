"""Organisation, entités, collaborateurs, fournisseurs, centres de coûts, cartes."""

import re
from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import select

from app.core.errors import NotFound, validation_error
from app.deps import Acc
from app.models import Card, CostCenter, Entity, Organization, Supplier, User
from app.schemas import CardIn, CardOut, CostCenterIn, CostCenterOut, EntityOut, OrganizationOut, SupplierOut, UserOut

router = APIRouter(tags=["Organisation"])


@router.get("/organization", response_model=OrganizationOut)
def get_organization(access: Acc):
    org = access.db.get(Organization, access.org_id)
    if org is None:
        raise NotFound("Organisation")
    return org


@router.get("/entities", response_model=list[EntityOut], summary="Entités accessibles")
def list_entities(access: Acc):
    rows = access.db.scalars(select(Entity).where(Entity.organization_id == access.org_id).order_by(Entity.id))
    return [e for e in rows if e.id in access.entity_ids]


# ---------- Collaborateurs ----------


@router.get("/users", response_model=list[UserOut])
def list_users(access: Acc, entity_id: Annotated[str | None, Query(alias="entityId")] = None):
    access.require("users:read")
    if entity_id:
        access.assert_entity(entity_id)
    return [
        u
        for u in sorted(access.users.values(), key=lambda u: u.id)
        if any(e in access.entity_ids for e in u.entity_ids) and (not entity_id or entity_id in u.entity_ids)
    ]


@router.get("/users/{user_id}", response_model=UserOut)
def get_user(user_id: str, access: Acc):
    # Sa propre fiche est toujours lisible ; sinon `users:read` ET au moins une entité commune, à défaut 404.
    if user_id == access.user_id:
        return access.user
    access.require("users:read")
    user = access.users.get(user_id)
    if user is None or not any(e in access.entity_ids for e in user.entity_ids):
        raise NotFound("Collaborateur")
    return user


# ---------- Fournisseurs ----------


@router.get("/suppliers", response_model=list[SupplierOut])
def list_suppliers(access: Acc):
    return list(access.db.scalars(select(Supplier).where(Supplier.organization_id == access.org_id).order_by(Supplier.name)))


# ---------- Centres de coûts ----------


@router.get("/cost-centers", response_model=list[CostCenterOut])
def list_cost_centers(
    access: Acc,
    entity_id: Annotated[str | None, Query(alias="entityId")] = None,
    type: Annotated[str | None, Query()] = None,
):
    if entity_id:
        access.assert_entity(entity_id)
    rows = access.db.scalars(select(CostCenter).where(CostCenter.organization_id == access.org_id).order_by(CostCenter.code))
    return [
        c
        for c in rows
        if c.entity_id in access.entity_ids and (not entity_id or c.entity_id == entity_id) and (not type or c.type == type)
    ]


def _check_cost_center(body: CostCenterIn) -> CostCenterIn:
    if not body.name.strip():
        raise validation_error("name", "Le nom est requis.")
    if not body.code.strip():
        raise validation_error("code", "Le code est requis.")
    return body


@router.post("/cost-centers", response_model=CostCenterOut, status_code=201)
def create_cost_center(body: CostCenterIn, access: Acc):
    access.require("cost-centers:manage")
    access.assert_entity(body.entity_id)
    _check_cost_center(body)
    cc = CostCenter(organization_id=access.org_id, **body.model_dump())
    access.db.add(cc)
    access.db.commit()
    return cc


@router.put("/cost-centers/{cc_id}", response_model=CostCenterOut)
def update_cost_center(cc_id: str, body: CostCenterIn, access: Acc):
    access.require("cost-centers:manage")
    cc = access.db.get(CostCenter, cc_id)
    if cc is None or cc.organization_id != access.org_id or cc.entity_id not in access.entity_ids:
        raise NotFound("Centre de coûts")
    access.assert_entity(body.entity_id)
    _check_cost_center(body)
    for key, value in body.model_dump().items():
        setattr(cc, key, value)
    access.db.commit()
    return cc


# ---------- Cartes ----------


def _card_visible(access, card: Card) -> bool:
    return card.organization_id == access.org_id and card.entity_id in access.entity_ids and (
        access.role != "member" or card.holder_user_id == access.user_id
    )


@router.get("/cards", response_model=list[CardOut])
def list_cards(
    access: Acc,
    entity_id: Annotated[str | None, Query(alias="entityId")] = None,
    holder_user_id: Annotated[str | None, Query(alias="holderUserId")] = None,
):
    access.require("cards:read")
    if entity_id:
        access.assert_entity(entity_id)
    return [
        c
        for c in sorted(access.cards.values(), key=lambda c: c.id)
        if _card_visible(access, c)
        and (not entity_id or c.entity_id == entity_id)
        and (not holder_user_id or c.holder_user_id == holder_user_id)
    ]


@router.get("/cards/{card_id}", response_model=CardOut)
def get_card(card_id: str, access: Acc):
    card = access.cards.get(card_id)
    if card is None or not _card_visible(access, card):
        raise NotFound("Carte")
    return card


def _check_card(access, body: CardIn) -> None:
    if not body.label.strip():
        raise validation_error("label", "Le libellé est requis.")
    if not re.fullmatch(r"\d{4}", body.last4):
        raise validation_error("last4", "Indiquez exactement les 4 derniers chiffres.")
    if body.monthly_limit_cents < 0:
        raise validation_error("monthlyLimitCents", "Plafond invalide.")
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", body.expires_at):
        raise validation_error("expiresAt", "Date d'expiration au format AAAA-MM.")
    holder: User | None = access.users.get(body.holder_user_id)
    if holder is None or body.entity_id not in holder.entity_ids:
        raise validation_error("holderUserId", "Le titulaire doit être membre de l'entité de la carte.")


@router.post("/cards", response_model=CardOut, status_code=201)
def create_card(body: CardIn, access: Acc):
    access.require("cards:manage")
    access.assert_entity(body.entity_id)
    _check_card(access, body)
    card = Card(organization_id=access.org_id, **{**body.model_dump(), "label": body.label.strip()})
    access.db.add(card)
    access.db.commit()
    return card


@router.put("/cards/{card_id}", response_model=CardOut, summary="Modifier une carte (désactivation : status=blocked)")
def update_card(card_id: str, body: CardIn, access: Acc):
    access.require("cards:manage")
    card = access.cards.get(card_id)
    if card is None or card.entity_id not in access.entity_ids:
        raise NotFound("Carte")
    access.assert_entity(body.entity_id)
    _check_card(access, body)
    for key, value in {**body.model_dump(), "label": body.label.strip()}.items():
        setattr(card, key, value)
    access.db.commit()
    return card
