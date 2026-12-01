"""Répartition analytique d'une facture sur plusieurs entités / centres de coûts.

Règle métier : UNE facture, UN paiement, PLUSIEURS imputations possibles.
La somme des montants imputés = total TTC, au centime près. Aucune seconde dépense n'est créée.
Exemple : 3 000 € → 60 % entité BE (1 800 €) + 40 % projet FR (1 200 €).
"""

from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.deps import RequestContext
from app.models import Allocation, CostCenter, Entity, Invoice, InvoiceStatus

CENT = Decimal("0.01")
HUNDRED = Decimal("100")


def split_amount(total: Decimal, percentages: list[Decimal]) -> list[Decimal]:
    """Découpe `total` selon les pourcentages ; le dernier absorbe l'arrondi pour que la somme soit exacte."""
    if not percentages:
        raise ValueError("au moins une part")
    amounts = [(total * p / HUNDRED).quantize(CENT, rounding=ROUND_HALF_UP) for p in percentages[:-1]]
    amounts.append(total - sum(amounts, Decimal("0")))
    return amounts


def set_allocations(db: Session, ctx: RequestContext, invoice: Invoice, items: list[dict]) -> list[Allocation]:
    if invoice.status == InvoiceStatus.REJECTED:
        raise AppError("ALLOCATION_INVALID", "Une facture rejetée ne peut pas être imputée.", 422)
    if invoice.total_incl_tax is None:
        raise AppError("ALLOCATION_INVALID", "La facture n'a pas de total TTC.", 422)
    if not items:
        raise AppError("ALLOCATION_INVALID", "Indiquez au moins une imputation.", 422)

    percentages = [Decimal(str(i["percentage"])).quantize(CENT) for i in items]
    if any(p <= 0 or p > HUNDRED for p in percentages):
        raise AppError("ALLOCATION_INVALID", "Chaque part doit être comprise entre 0 et 100 %.", 422)
    if sum(percentages) != HUNDRED:
        raise AppError(
            "ALLOCATION_INVALID",
            f"La somme des parts doit faire 100 % (actuellement {sum(percentages)} %).",
            422,
            {"sum": str(sum(percentages))},
        )

    seen = set()
    for item in items:
        entity_id, cc_id = item.get("entity_id"), item.get("cost_center_id")
        if not entity_id and not cc_id:
            raise AppError("ALLOCATION_INVALID", "Chaque imputation vise une entité ou un centre de coûts.", 422)
        key = (entity_id, cc_id)
        if key in seen:
            raise AppError("ALLOCATION_INVALID", "La même cible apparaît deux fois.", 422)
        seen.add(key)
        if entity_id:
            ent = db.get(Entity, entity_id)
            if ent is None or ent.organization_id != ctx.organization_id:
                raise AppError("NOT_FOUND", "Entité introuvable.", 404)
        if cc_id:
            cc = db.get(CostCenter, cc_id)
            if cc is None or cc.organization_id != ctx.organization_id:
                raise AppError("NOT_FOUND", "Centre de coûts introuvable.", 404)

    amounts = split_amount(Decimal(invoice.total_incl_tax), percentages)
    invoice.allocations = [
        Allocation(
            organization_id=ctx.organization_id,
            entity_id=item.get("entity_id"),
            cost_center_id=item.get("cost_center_id"),
            percentage=pct,
            amount=amount,
            note=item.get("note"),
        )
        for item, pct, amount in zip(items, percentages, amounts, strict=True)
    ]
    db.commit()
    db.refresh(invoice)
    return invoice.allocations
