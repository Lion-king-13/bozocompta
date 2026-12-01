import uuid

from fastapi import APIRouter
from sqlalchemy import select

from app.deps import DB, Ctx, get_owned
from app.models import Reconciliation
from app.schemas import ReconciliationOut
from app.services.matching import decide

router = APIRouter(prefix="/reconciliations", tags=["Rapprochements"])


@router.get("", response_model=list[ReconciliationOut])
def list_reconciliations(db: DB, ctx: Ctx, status: str | None = "suggested"):
    q = select(Reconciliation).where(Reconciliation.organization_id == ctx.organization_id)
    if status:
        q = q.where(Reconciliation.status == status)
    return db.scalars(q.order_by(Reconciliation.score.desc())).all()


@router.post("/{rec_id}/confirm", response_model=ReconciliationOut)
def confirm(rec_id: uuid.UUID, db: DB, ctx: Ctx):
    return decide(db, ctx, get_owned(db, Reconciliation, rec_id, ctx, "Rapprochement"), confirm=True)


@router.post("/{rec_id}/reject", response_model=ReconciliationOut)
def reject(rec_id: uuid.UUID, db: DB, ctx: Ctx):
    return decide(db, ctx, get_owned(db, Reconciliation, rec_id, ctx, "Rapprochement"), confirm=False)
