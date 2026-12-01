"""Analyses IA : le serveur DÉTECTE des candidats avec des règles chiffrées, puis l'IA les TRIE, les EXPLIQUE
et propose une action. Résultat enregistré dans `ai_insights`.

Pourquoi ce découpage ?
- les règles sont gratuites, exactes et explicables (pas d'hallucination sur les montants) ;
- l'IA n'intervient que là où elle apporte quelque chose : juger que « DataViz Pro » et « ChartBoard »
  font la même chose, rédiger une recommandation lisible ;
- on envoie au modèle un petit résumé (ids courts, montants), pas toute la base : moins de tokens.
"""

import json
import statistics
from collections import defaultdict
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.deps import RequestContext
from app.models import AIInsight, InsightType, Invoice, InvoiceStatus, Subscription, Supplier
from app.services.ai.gateway import run_ai
from app.services.ai.prompts import INSIGHTS_SYSTEM
from app.services.extraction import normalize_name
from app.services.finance import monthly_equivalent_cents

PRICE_INCREASE_MIN_BP = 1_000  # +10 %
ANOMALY_FACTOR = Decimal("2.5")  # 2,5 × la médiane habituelle


class InsightItem(BaseModel):
    candidate_id: str
    keep: bool
    severity: Literal["info", "warning", "critical"]
    title: str
    explanation: str
    recommendation: str
    estimated_monthly_saving: float | None
    related_ids: list[str]


class InsightsOutput(BaseModel):
    insights: list[InsightItem]


def _euros(cents: int) -> float:
    return round(cents / 100, 2)


def detect_candidates(db: Session, organization_id: str) -> tuple[list[dict], dict[str, dict], dict[str, str]]:
    """Candidats envoyés à l'IA + métadonnées serveur (ids complets, jamais confiés à l'IA)."""
    candidates: list[dict] = []
    meta: dict[str, dict] = {}
    short_ids: dict[str, str] = {}  # id court → id réel
    counters: dict[str, int] = defaultdict(int)

    def ref(prefix: str, real_id: str) -> str:
        for short, real in short_ids.items():
            if real == real_id and short.startswith(prefix):
                return short
        counters[prefix] += 1
        short = f"{prefix}{counters[prefix]}"
        short_ids[short] = real_id
        return short

    def add(kind: str, payload: dict, invoices=(), transactions=(), subscriptions=(), entities=()):
        cid = f"c{len(candidates) + 1}"
        candidates.append({"id": cid, "type": kind, **payload})
        meta[cid] = {
            "kind": kind,
            "invoice_ids": [i.id for i in invoices],
            "transaction_ids": list(transactions),
            "subscription_ids": [s.id for s in subscriptions],
            "entity_ids": {e for e in entities},
        }

    suppliers = {s.id: s.name for s in db.scalars(select(Supplier).where(Supplier.organization_id == organization_id))}
    invoices = list(
        db.scalars(select(Invoice).where(Invoice.organization_id == organization_id, Invoice.status != InvoiceStatus.CANCELLED))
    )

    # 1. Doublons : même fournisseur, même TTC, à 7 jours au plus (ou même numéro)
    by_key: dict[tuple, list[Invoice]] = defaultdict(list)
    for inv in invoices:
        by_key[(inv.supplier_id, inv.total_incl_vat_cents)].append(inv)
    for (supplier_id, total), group in by_key.items():
        group.sort(key=lambda i: (i.issue_date, i.id))
        for a, b in zip(group, group[1:], strict=False):
            if (b.issue_date - a.issue_date).days <= 7 or a.number.strip().lower() == b.number.strip().lower():
                add(
                    InsightType.DUPLICATE,
                    {
                        "supplier": suppliers.get(supplier_id),
                        "amount": _euros(total),
                        "invoices": [{"id": ref("i", x.id), "number": x.number, "date": str(x.issue_date)} for x in (a, b)],
                    },
                    invoices=(a, b),
                    entities=(a.entity_id, b.entity_id),
                )

    # 2. Hausses de prix : même fournisseur + même libellé de ligne, prix unitaire en hausse ≥ 10 %
    history: dict[tuple, list[tuple]] = defaultdict(list)
    for inv in invoices:
        for ln in inv.lines:
            history[(inv.supplier_id, normalize_name(ln.description))].append((inv.issue_date, ln.unit_price_cents, inv, ln))
    for points in history.values():
        if len(points) < 2:
            continue
        points.sort(key=lambda p: (p[0], p[2].id))
        (d0, p0, inv0, ln0), (d1, p1, inv1, ln1) = points[-2], points[-1]
        if p0 > 0 and (p1 - p0) * 10_000 >= PRICE_INCREASE_MIN_BP * p0:
            add(
                InsightType.PRICE_INCREASE,
                {
                    "supplier": suppliers.get(inv1.supplier_id),
                    "item": ln0.description,
                    "previous": {"date": str(d0), "unit_price": _euros(p0), "invoice": ref("i", inv0.id)},
                    "latest": {"date": str(d1), "unit_price": _euros(p1), "quantity": ln1.quantity, "invoice": ref("i", inv1.id)},
                    "increase_pct": round((p1 - p0) / p0 * 100, 1),
                },
                invoices=(inv0, inv1),
                entities=(inv0.entity_id, inv1.entity_id),
            )

    # 3. Anomalies : facture ≥ 2,5 × la médiane des factures précédentes du même fournisseur (≥ 3 points)
    by_supplier: dict[str, list[Invoice]] = defaultdict(list)
    for inv in invoices:
        by_supplier[inv.supplier_id].append(inv)
    for group in by_supplier.values():
        if len(group) < 4:
            continue
        group.sort(key=lambda i: (i.issue_date, i.id))
        latest, previous = group[-1], group[:-1]
        median = Decimal(str(statistics.median(i.total_incl_vat_cents for i in previous)))
        if median > 0 and Decimal(latest.total_incl_vat_cents) >= ANOMALY_FACTOR * median:
            add(
                InsightType.ANOMALY,
                {
                    "supplier": suppliers.get(latest.supplier_id),
                    "amount": _euros(latest.total_incl_vat_cents),
                    "usual_median": float(median / 100),
                    "invoice": ref("i", latest.id),
                },
                invoices=(latest,),
                entities=(latest.entity_id,),
            )

    # 4. Abonnements actifs → l'IA juge lesquels font doublon fonctionnel
    subs = list(
        db.scalars(select(Subscription).where(Subscription.organization_id == organization_id, Subscription.status == "active"))
    )
    if len(subs) >= 2:
        add(
            "subscriptions_review",
            {
                "subscriptions": [
                    {
                        "id": ref("s", s.id),
                        "merchant": suppliers.get(s.supplier_id, ""),
                        "description": s.name,
                        "monthly_amount": _euros(monthly_equivalent_cents(s.amount_cents, s.frequency)),
                    }
                    for s in subs
                ]
            },
        )
    meta["_subs"] = {s.id: s for s in subs}
    return candidates, meta, short_ids


def _same_insight_exists(db: Session, organization_id: str, insight: AIInsight) -> bool:
    key = (sorted(insight.related_invoice_ids), sorted(insight.related_transaction_ids), sorted(insight.related_subscription_ids))
    for existing in db.scalars(select(AIInsight).where(AIInsight.organization_id == organization_id, AIInsight.type == insight.type)):
        if (sorted(existing.related_invoice_ids), sorted(existing.related_transaction_ids), sorted(existing.related_subscription_ids)) == key:
            return True
    return False


def generate_insights(db: Session, ctx: RequestContext, simulate: str | None = None) -> list[AIInsight]:
    """Lance l'analyse et enregistre les NOUVELLES analyses (une analyse déjà connue, même écartée, n'est pas recréée)."""
    candidates, meta, short_ids = detect_candidates(db, ctx.organization_id)
    if not candidates:
        return []

    output, usage = run_ai(
        db,
        ctx,
        feature="insight_generation",
        system=INSIGHTS_SYSTEM,
        user="Candidats :\n" + json.dumps(candidates, ensure_ascii=False),
        schema_name="spending_insights",
        output_model=InsightsOutput,
        simulate=simulate,
    )

    subs_by_id: dict[str, Subscription] = meta["_subs"]
    created: list[AIInsight] = []
    for item in output.insights:
        info = meta.get(item.candidate_id)
        if info is None or item.candidate_id == "_subs" or not item.keep:
            continue  # candidat inventé par l'IA ou jugé non pertinent
        if info["kind"] == "subscriptions_review":
            sub_ids = [short_ids[s] for s in item.related_ids if s in short_ids and short_ids[s] in subs_by_id]
            if len(sub_ids) < 2:
                continue  # un « doublon » d'abonnement suppose au moins deux abonnements réels
            kind = InsightType.REDUNDANT_SUBSCRIPTION
            related = {"invoice_ids": [], "transaction_ids": [], "subscription_ids": sub_ids}
            entities = {subs_by_id[s].entity_id for s in sub_ids}
        else:
            kind = info["kind"]
            related = info
            entities = info["entity_ids"]

        saving = item.estimated_monthly_saving
        insight = AIInsight(
            organization_id=ctx.organization_id,
            entity_id=next(iter(entities)) if len(entities) == 1 else None,
            type=kind,
            severity=item.severity,
            title=item.title[:200],
            description=f"{item.explanation.strip()} {item.recommendation.strip()}".strip(),
            related_invoice_ids=related["invoice_ids"],
            related_transaction_ids=related["transaction_ids"],
            related_subscription_ids=related["subscription_ids"],
            # L'IA estime une économie MENSUELLE en euros ; le contrat attend une économie ANNUELLE en centimes.
            estimated_savings_cents=round(saving * 100) * 12 if saving is not None and saving > 0 else None,
            status="open",
            ai_model=usage.model,
            ai_usage_id=usage.id,
        )
        if _same_insight_exists(db, ctx.organization_id, insight):
            continue
        db.add(insight)
        db.flush()
        created.append(insight)
    db.commit()
    return created
