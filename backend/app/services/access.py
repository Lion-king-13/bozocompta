"""Contrôle d'accès et visibilité des données — les MÊMES règles que frontend/src/services/mock/access.ts
(arbitrages D7, QA-03, QA-05, QA-20), mais appliquées ici pour de vrai.

- `admin` / `finance` : toute l'organisation ;
- `manager` : ses entités ; une transaction est visible si elle est PAYÉE par OU IMPUTÉE à une de ses entités ;
- `member` : uniquement les transactions de SES cartes.

Les données d'une organisation de démo étant petites, elles sont chargées une fois par requête
(propriétés mises en cache) : les règles restent lisibles et identiques à celles du frontend.
"""

from collections import defaultdict
from functools import cached_property

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, NotFound, forbidden
from app.models import Allocation, Card, Entity, Invoice, Reconciliation, Transaction, User
from app.services.permissions import has_full_access, has_permission


class Access:
    def __init__(self, db: Session, user: User, plan_id: str):
        self.db = db
        self.user = user
        self.plan_id = plan_id

    # ---------- Identité et permissions ----------

    @property
    def user_id(self) -> str:
        return self.user.id

    @property
    def org_id(self) -> str:
        return self.user.organization_id

    @property
    def role(self) -> str:
        return self.user.role

    @property
    def full_access(self) -> bool:
        return has_full_access(self.role)

    def can(self, permission: str) -> bool:
        return has_permission(self.role, permission)

    def require(self, permission: str) -> None:
        if not self.can(permission):
            raise forbidden()

    # ---------- Entités ----------

    @cached_property
    def org_entity_ids(self) -> list[str]:
        return list(self.db.scalars(select(Entity.id).where(Entity.organization_id == self.org_id).order_by(Entity.id)))

    @cached_property
    def entity_ids(self) -> set[str]:
        """Entités accessibles à l'utilisateur."""
        if self.full_access:
            return set(self.org_entity_ids)
        mine = set(self.user.entity_ids)
        return {e for e in self.org_entity_ids if e in mine}

    def assert_entity(self, entity_id: str) -> None:
        if entity_id not in self.entity_ids:
            raise forbidden("Vous n'avez pas accès à cette entité.")

    # ---------- Données de l'organisation (chargées une fois) ----------

    @cached_property
    def transactions(self) -> list[Transaction]:
        return list(self.db.scalars(select(Transaction).where(Transaction.organization_id == self.org_id)))

    @cached_property
    def transactions_by_id(self) -> dict[str, Transaction]:
        return {t.id: t for t in self.transactions}

    @cached_property
    def allocations_by_tx(self) -> dict[str, list[Allocation]]:
        by_tx: dict[str, list[Allocation]] = defaultdict(list)
        rows = self.db.scalars(select(Allocation).where(Allocation.organization_id == self.org_id).order_by(Allocation.position))
        for a in rows:
            by_tx[a.transaction_id].append(a)
        return by_tx

    @cached_property
    def reconciliations(self) -> list[Reconciliation]:
        return list(
            self.db.scalars(
                select(Reconciliation)
                .where(Reconciliation.organization_id == self.org_id)
                .order_by(Reconciliation.suggested_at, Reconciliation.id)
            )
        )

    @cached_property
    def cards(self) -> dict[str, Card]:
        return {c.id: c for c in self.db.scalars(select(Card).where(Card.organization_id == self.org_id))}

    @cached_property
    def users(self) -> dict[str, User]:
        return {u.id: u for u in self.db.scalars(select(User).where(User.organization_id == self.org_id))}

    def reset_cache(self) -> None:
        """À appeler après une écriture qui change les données chargées."""
        for name in ("transactions", "transactions_by_id", "allocations_by_tx", "reconciliations", "cards", "users"):
            self.__dict__.pop(name, None)

    # ---------- Règles de visibilité ----------

    def imputed_entity_ids(self, tx: Transaction) -> list[str]:
        explicit = self.allocations_by_tx.get(tx.id, [])
        return list(dict.fromkeys(a.entity_id for a in explicit)) if explicit else [tx.entity_id]

    def tx_concerns_entity(self, tx: Transaction, entity_id: str) -> bool:
        """Filtre `entityId` des listes : payée par cette entité OU une part lui est imputée."""
        return tx.entity_id == entity_id or entity_id in self.imputed_entity_ids(tx)

    def card_holder_id(self, tx: Transaction) -> str | None:
        if not tx.card_id:
            return None
        card = self.cards.get(tx.card_id)
        return card.holder_user_id if card else None

    def tx_visible(self, tx: Transaction) -> bool:
        if tx.organization_id != self.org_id:
            return False
        if self.role == "member":
            return self.card_holder_id(tx) == self.user_id
        if tx.entity_id in self.entity_ids:
            return True
        return any(e in self.entity_ids for e in self.imputed_entity_ids(tx))

    def visible_transactions(self) -> list[Transaction]:
        return [t for t in self.transactions if self.tx_visible(t)]

    def confirmed_tx_of(self, invoice_id: str) -> Transaction | None:
        for r in self.reconciliations:
            if r.invoice_id == invoice_id and r.status == "confirmed":
                return self.transactions_by_id.get(r.transaction_id)
        return None

    def invoice_visible(self, invoice: Invoice) -> bool:
        if invoice.organization_id != self.org_id:
            return False
        tx = self.confirmed_tx_of(invoice.id)
        if self.role == "member":
            return tx is not None and self.tx_visible(tx)
        if invoice.entity_id in self.entity_ids:
            return True
        return tx is not None and self.tx_visible(tx)

    def invoice_concerns_entity(self, invoice: Invoice, entity_id: str) -> bool:
        if invoice.entity_id == entity_id:
            return True
        tx = self.confirmed_tx_of(invoice.id)
        return tx is not None and self.tx_concerns_entity(tx, entity_id)

    def can_see_holder(self, holder_id: str) -> bool:
        """Peut-on afficher NOMINATIVEMENT la dépense de ce porteur de carte ?"""
        if self.full_access:
            return True
        if self.role == "member":
            return holder_id == self.user_id
        holder = self.users.get(holder_id)
        return holder is not None and any(e in self.entity_ids for e in holder.entity_ids)

    # ---------- Chargement sécurisé ----------

    def get_invoice(self, invoice_id: str) -> Invoice:
        self.require("invoices:read")
        invoice = self.db.get(Invoice, invoice_id)
        if invoice is None or not self.invoice_visible(invoice):
            raise NotFound("Facture")
        return invoice

    def get_transaction(self, transaction_id: str) -> Transaction:
        tx = self.transactions_by_id.get(transaction_id)
        if tx is None or not self.tx_visible(tx):
            raise NotFound("Transaction")
        return tx

    def get_owned(self, model, obj_id: str, what: str):
        """Objet de l'organisation courante, sinon 404 (on ne révèle pas l'existence des données des autres)."""
        obj = self.db.get(model, obj_id)
        if obj is None or getattr(obj, "organization_id", None) != self.org_id:
            raise NotFound(what)
        return obj


def unauthenticated(message: str = "Votre session a expiré. Reconnectez-vous.") -> AppError:
    return AppError("UNAUTHENTICATED", message, 401)
