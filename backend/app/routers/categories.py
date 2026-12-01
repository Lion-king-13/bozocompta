import re

from fastapi import APIRouter, Response
from sqlalchemy import select

from app.core.errors import NotFound, conflict, validation_error
from app.deps import Acc
from app.models import Budget, Category, Invoice, Subscription, Transaction
from app.schemas import CategoryIn, CategoryOut

router = APIRouter(prefix="/categories", tags=["Catégories"])


def _check(access, body: CategoryIn, except_id: str | None = None) -> None:
    if not body.name.strip():
        raise validation_error("name", "Le nom est requis.")
    if not re.fullmatch(r"[A-Z0-9_-]{2,20}", body.code):
        raise validation_error("code", "Code : 2 à 20 caractères A-Z, 0-9, _ ou -.")
    taken = access.db.scalar(
        select(Category.id).where(Category.organization_id == access.org_id, Category.code == body.code, Category.id != (except_id or ""))
    )
    if taken:
        raise validation_error("code", "Ce code existe déjà.")


def _get(access, category_id: str) -> Category:
    category = access.db.get(Category, category_id)
    if category is None or category.organization_id != access.org_id:
        raise NotFound("Catégorie")
    return category


@router.get("", response_model=list[CategoryOut])
def list_categories(access: Acc):
    return list(access.db.scalars(select(Category).where(Category.organization_id == access.org_id).order_by(Category.name)))


@router.post("", response_model=CategoryOut, status_code=201)
def create_category(body: CategoryIn, access: Acc):
    access.require("categories:manage")
    _check(access, body)
    category = Category(organization_id=access.org_id, code=body.code, name=body.name.strip())
    access.db.add(category)
    access.db.commit()
    return category


@router.put("/{category_id}", response_model=CategoryOut)
def update_category(category_id: str, body: CategoryIn, access: Acc):
    access.require("categories:manage")
    category = _get(access, category_id)
    _check(access, body, except_id=category_id)
    category.code, category.name = body.code, body.name.strip()
    access.db.commit()
    return category


@router.delete("/{category_id}", status_code=204)
def delete_category(category_id: str, access: Acc):
    access.require("categories:manage")
    category = _get(access, category_id)
    db = access.db
    used = any(
        db.scalar(select(model.id).where(model.category_id == category_id).limit(1))
        for model in (Invoice, Transaction, Budget, Subscription)
    )
    if used:
        raise conflict("Cette catégorie est utilisée : elle ne peut pas être supprimée.")
    db.delete(category)
    db.commit()
    return Response(status_code=204)
