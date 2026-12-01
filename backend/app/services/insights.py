"""Conseils d'optimisation : le serveur DÉTECTE des candidats avec des règles chiffrées,
puis l'IA les TRIE, les EXPLIQUE et propose une action. Résultat enregistré dans `ai_insights`.

Pourquoi ce découpage ?
- les règles sont gratuites, exactes et explicables (pas d'hallucination sur les montants) ;
- l'IA n'intervient que là où elle apporte quelque chose : juger que « MeetNow » et « TalkSpace »
  font la même chose, rédiger une recommandation lisible ;
- on envoie au modèle un petit résumé (ids courts, montants), pas toute la base : moins de tokens.
"""

import json
import statistics
from collections import defaultdict
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.deps import RequestContext
from app.models import AIInsight, Category, InsightKind, Invoice, InvoiceStatus, Transaction
from app.services.ai.gateway import run_ai
from app.services.ai.prompts import INSIGHTS_SYSTEM
from app.services.matching import normalize_name

PRICE_INCREASE_MIN = Decimal("0.10")  # +10 %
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


class _Refs:
    """Ids courts (i1, t1, s1…) envoyés à l'IA à la place des UUID : moins de tokens, pas d'id inventable."""

    def __init__(self):
        self.to_uuid: dict[str, tuple[str, str]] = {}
        self._counters: dict[str, int] = defaultdict(int)
        self._by_uuid: dict[str, str] = {}

    def ref(self, prefix: str, kind: str, obj_id) -> str:
        key = f"{kind}:{obj_id}"
        if key not in self._by_uuid:
            self._counters[prefix] += 1
            short = f"{prefix}{self._counters[prefix]}"
            self._by_uuid[key] = short
            self.to_uuid[short] = (kind, str(obj_id))
        return self._by_uuid[key]


def _money(value) -> float:
    return float(Decimal(value).quantize(Decimal("0.01")))


def detect_candidates(db: Session, organization_id) -> tuple[list[dict], _Refs, dict[str, dict]]:
    refs = _Refs()
    candidates: list[dict] = []
    meta: dict[str, dict] = {}  # infos serveur par candidat (type, ids complets) — jamais confiées à l'IA

    def add(kind: str, payload: dict, invoice_ids=(), transaction_ids=()):
        cid = f"c{len(candidates) + 1}"
        candidates.append({"id": cid, "type": kind, **payload})
        meta[cid] = {
            "kind": kind,
            "invoice_ids": [str(i) for i in invoice_ids],
            "transaction_ids": [str(t) for t in transaction_ids],
        }

    invoices = db.scalars(
        select(Invoice).where(
            Invoice.organization_id == organization_id,
            Invoice.status != InvoiceStatus.REJECTED,
            Invoice.total_incl_tax.is_not(None),
            Invoice.invoice_date.is_not(None),
        )
    ).all()

    # 1. Doublons de factures : même fournisseur, même montant, à moins de 7 jours (ou même numéro)
    by_key: dict[tuple, list[Invoice]] = defaultdict(list)
    for inv in invoices:
        by_key[(normalize_name(inv.supplier_name), Decimal(inv.total_incl_tax))].append(inv)
    for (_, total), group in by_key.items():
        group.sort(key=lambda i: i.invoice_date)
        for a, b in zip(group, group[1:], strict=False):
            if (b.invoice_date - a.invoice_date).days <= 7 or (a.invoice_number and a.invoice_number == b.invoice_number):
                add(
                    InsightKind.DUPLICATE,
                    {
                        "supplier": a.supplier_name,
                        "amount": _money(total),
                        "invoices": [{"id": refs.ref("i", "invoice", x.id), "number": x.invoice_number, "date": str(x.invoice_date)} for x in (a, b)],
                    },
                    invoice_ids=(a.id, b.id),
                )

    # 2. Hausses de prix : même fournisseur + même libellé de ligne, prix unitaire en hausse ≥ 10 %
    history: dict[tuple, list[tuple]] = defaultdict(list)
    for inv in invoices:
        for ln in inv.lines:
            history[(normalize_name(inv.supplier_name), normalize_name(ln.description))].append((inv.invoice_date, Decimal(ln.unit_price), inv, ln))
    for points in history.values():
        if len(points) < 2:
            continue
        points.sort(key=lambda p: p[0])
        (d0, p0, inv0, ln0), (d1, p1, inv1, ln1) = points[-2], points[-1]
        if p0 > 0 and (p1 - p0) / p0 >= PRICE_INCREASE_MIN:
            add(
                InsightKind.PRICE_INCREASE,
                {
                    "supplier": inv1.supplier_name,
                    "item": ln0.description,
                    "previous": {"date": str(d0), "unit_price": _money(p0), "invoice": refs.ref("i", "invoice", inv0.id)},
                    "latest": {
                        "date": str(d1),
                        "unit_price": _money(p1),
                        "quantity": float(ln1.quantity),
                        "invoice": refs.ref("i", "invoice", inv1.id),
                    },
                    "increase_pct": round(float((p1 - p0) / p0 * 100), 1),
                },
                invoice_ids=(inv0.id, inv1.id),
            )

    # 3. Anomalies : facture ≥ 2,5 × la médiane des factures précédentes du même fournisseur (≥ 3 points)
    by_supplier: dict[str, list[Invoice]] = defaultdict(list)
    for inv in invoices:
        by_supplier[normalize_name(inv.supplier_name)].append(inv)
    for group in by_supplier.values():
        if len(group) < 4:
            continue
        group.sort(key=lambda i: i.invoice_date)
        latest, previous = group[-1], group[:-1]
        median = Decimal(str(statistics.median(Decimal(i.total_incl_tax) for i in previous)))
        if median > 0 and Decimal(latest.total_incl_tax) >= ANOMALY_FACTOR * median:
            add(
                InsightKind.ANOMALY,
                {
                    "supplier": latest.supplier_name,
                    "amount": _money(latest.total_incl_tax),
                    "usual_median": _money(median),
                    "invoice": refs.ref("i", "invoice", latest.id),
                },
                invoice_ids=(latest.id,),
            )

    # 4. Abonnements récurrents (paiements mensuels) → l'IA juge lesquels font doublon fonctionnel
    txs = db.scalars(select(Transaction).where(Transaction.organization_id == organization_id)).all()
    category_names = dict(db.execute(select(Category.id, Category.name).where(Category.organization_id == organization_id)).all())
    by_merchant: dict[str, list[Transaction]] = defaultdict(list)
    for tx in txs:
        by_merchant[normalize_name(tx.merchant)].append(tx)
    subscriptions = []
    for group in by_merchant.values():
        if len(group) < 2:
            continue
        group.sort(key=lambda t: t.booking_date)
        gaps = [(b.booking_date - a.booking_date).days for a, b in zip(group, group[1:], strict=False)]
        if all(25 <= g <= 35 for g in gaps):
            last = group[-1]
            sid = refs.ref("s", "subscription", normalize_name(last.merchant))
            meta.setdefault("_subs", {})[sid] = [str(t.id) for t in group]
            subscriptions.append(
                {
                    "id": sid,
                    "merchant": last.merchant,
                    "monthly_amount": _money(last.amount),
                    "category": category_names.get(last.category_id),
                    "description": last.description,
                    "months_paid": len(group),
                }
            )
    if len(subscriptions) >= 2:
        add("subscriptions_review", {"subscriptions": subscriptions})

    return candidates, refs, meta


def generate_insights(db: Session, ctx: RequestContext, simulate: str | None = None) -> dict:
    candidates, refs, meta = detect_candidates(db, ctx.organization_id)
    if not candidates:
        return {"candidates": 0, "insights": [], "ai_called": False}

    output, usage = run_ai(
        db,
        ctx,
        feature="spending_insights",
        system=INSIGHTS_SYSTEM,
        user="Candidats :\n" + json.dumps(candidates, ensure_ascii=False),
        schema_name="spending_insights",
        output_model=InsightsOutput,
        simulate=simulate,
    )

    # On remplace les conseils encore ouverts par la nouvelle analyse
    db.execute(delete(AIInsight).where(AIInsight.organization_id == ctx.organization_id, AIInsight.status == "open"))

    subs_map: dict[str, list[str]] = meta.get("_subs", {})
    created: list[AIInsight] = []
    for item in output.insights:
        info = meta.get(item.candidate_id)
        if info is None or not item.keep:
            continue  # candidat inventé par l'IA ou jugé non pertinent
        if info["kind"] == "subscriptions_review":
            subs = [s for s in item.related_ids if s in subs_map]
            if len(subs) < 2:
                continue  # un « doublon » d'abonnement suppose au moins deux abonnements réels
            kind = InsightKind.REDUNDANT_SUBSCRIPTION
            related = {
                "transaction_ids": [t for s in subs for t in subs_map[s]],
                "merchants": [refs.to_uuid[s][1] for s in subs],
                "invoice_ids": [],
            }
        else:
            kind = info["kind"]
            related = {"invoice_ids": info["invoice_ids"], "transaction_ids": info["transaction_ids"]}

        saving = item.estimated_monthly_saving
        saving = Decimal(str(saving)).quantize(Decimal("0.01")) if saving is not None and saving >= 0 else None
        insight = AIInsight(
            organization_id=ctx.organization_id,
            kind=kind,
            severity=item.severity,
            title=item.title[:200],
            explanation=item.explanation,
            recommendation=item.recommendation,
            estimated_monthly_saving=saving,
            related=related,
            ai_model=usage.model,
            ai_usage_id=usage.id,
        )
        db.add(insight)
        created.append(insight)
    db.commit()
    return {"candidates": len(candidates), "insights": created, "ai_called": True}
