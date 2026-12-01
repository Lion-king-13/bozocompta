"""RGPD : export des données personnelles, suppression du compte ou des données de l'organisation."""

import json

from fastapi import APIRouter
from sqlalchemy import delete, select

from app.core import clock
from app.deps import Acc
from app.models import (
    AIInsight,
    AIUsage,
    Allocation,
    AuthSession,
    Budget,
    Card,
    DataExport,
    DeletionRequest,
    Document,
    ImportBatch,
    Invoice,
    InvoiceDraft,
    Reconciliation,
    Subscription,
    Transaction,
)
from app.schemas import (
    AiUsageRecordOut,
    CardOut,
    DataExportOut,
    DeletionRequestIn,
    DeletionRequestOut,
    TransactionOut,
    UserOut,
)

router = APIRouter(prefix="/privacy", tags=["Confidentialité (RGPD)"])


@router.post("/export", response_model=DataExportOut, summary="Exporter mes données personnelles (JSON)")
def export_my_data(access: Acc):
    access.require("privacy:self")
    user = access.user
    cards = [c for c in access.cards.values() if c.holder_user_id == user.id]
    card_ids = {c.id for c in cards}
    usage = access.db.scalars(select(AIUsage).where(AIUsage.user_id == user.id, AIUsage.status == "success"))
    now = clock.now()
    content = {
        "generatedAt": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "notice": "Export des données personnelles CashLens.",
        "profile": UserOut.model_validate(user).model_dump(mode="json", by_alias=True),
        "cards": [CardOut.model_validate(c).model_dump(mode="json", by_alias=True) for c in cards],
        "cardTransactions": [
            TransactionOut.model_validate(t).model_dump(mode="json", by_alias=True) for t in access.transactions if t.card_id in card_ids
        ],
        "aiUsage": [
            AiUsageRecordOut.model_validate(
                {
                    "id": r.id,
                    "organization_id": r.organization_id,
                    "user_id": r.user_id,
                    "feature": r.feature,
                    "date": r.created_at.date(),
                    "input_tokens": r.input_tokens,
                    "output_tokens": r.output_tokens,
                    "cost_cents": r.cost_cents,
                }
            ).model_dump(mode="json", by_alias=True)
            for r in usage
        ],
    }
    record = DataExport(
        organization_id=access.org_id, requested_by_user_id=user.id, requested_at=now, file_name=f"cashlens-export-{user.id}.json"
    )
    access.db.add(record)
    access.db.commit()
    return {
        "id": record.id,
        "requested_at": record.requested_at,
        "requested_by_user_id": user.id,
        "file_name": record.file_name,
        "content": json.dumps(content, ensure_ascii=False, indent=2),
    }


@router.post("/deletion-requests", response_model=DeletionRequestOut, status_code=201, summary="Supprimer mon compte ou les données")
def request_deletion(body: DeletionRequestIn, access: Acc):
    access.require("privacy:organization" if body.scope == "organization" else "privacy:self")
    db, user, org_id = access.db, access.user, access.org_id
    request = DeletionRequest(
        organization_id=org_id, scope=body.scope, status="completed", requested_at=clock.now(), requested_by_user_id=user.id
    )
    db.add(request)
    if body.scope == "my_account":
        # Pseudonymisation plutôt que suppression : aucune référence orpheline (cartes, rapprochements,
        # imports, consommation IA). Les données personnelles sont effacées, le compte est désactivé.
        user.first_name, user.last_name = "Utilisateur", "supprimé"
        user.email = f"supprime-{user.id}@invalid.test"
        user.job_title = ""
        user.active = False
        user.password_hash = None
        for card in db.scalars(select(Card).where(Card.holder_user_id == user.id)):
            card.status = "blocked"
        db.execute(delete(AuthSession).where(AuthSession.user_id == user.id))
    else:
        # Données financières de l'organisation (les comptes utilisateurs et les entités sont conservés).
        models = (Reconciliation, Allocation, InvoiceDraft, Invoice, Document, Transaction, ImportBatch, Budget, Subscription, AIInsight, AIUsage)
        for model in models:
            for obj in db.scalars(select(model).where(model.organization_id == org_id)):
                db.delete(obj)
            db.flush()
    db.commit()
    return request


@router.get("/deletion-requests", response_model=list[DeletionRequestOut])
def list_deletion_requests(access: Acc):
    return list(
        access.db.scalars(
            select(DeletionRequest).where(DeletionRequest.requested_by_user_id == access.user_id).order_by(DeletionRequest.requested_at)
        )
    )
