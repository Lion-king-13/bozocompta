from fastapi import APIRouter
from sqlalchemy import select

from app.core.errors import AppError
from app.deps import DB, Ctx
from app.models import Category
from app.schemas import CategoryIn, CategoryOut

router = APIRouter(prefix="/categories", tags=["Catégories"])


@router.get("", response_model=list[CategoryOut])
def list_categories(db: DB, ctx: Ctx):
    return db.scalars(select(Category).where(Category.organization_id == ctx.organization_id).order_by(Category.name)).all()


@router.post("", response_model=CategoryOut, status_code=201)
def create_category(body: CategoryIn, db: DB, ctx: Ctx):
    name = body.name.strip()
    exists = db.scalar(select(Category.id).where(Category.organization_id == ctx.organization_id, Category.name == name))
    if exists:
        raise AppError("CONFLICT", "Cette catégorie existe déjà.", 409)
    cat = Category(organization_id=ctx.organization_id, name=name)
    db.add(cat)
    db.commit()
    db.refresh(cat)
    return cat
