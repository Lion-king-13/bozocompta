"""Données de démonstration fictives (organisation, entités BE/FR, Alice et ses cartes…).

Le membre C pourra reprendre/étendre ce seed. Utilisé aussi par les tests.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Card, Category, CostCenter, Entity, Membership, Organization, Plan, User

DEMO_ORG = "CashLens Demo Group"
CATEGORIES = [
    "Matériel informatique",
    "Logiciels & abonnements",
    "Déplacements",
    "Repas & réceptions",
    "Fournitures de bureau",
]


def seed_demo(db: Session, org_name: str = DEMO_ORG, email_domain: str = "demo.cashlens.test") -> dict:
    existing = db.scalar(select(Organization).where(Organization.name == org_name))
    if existing:
        users = db.scalars(select(User).where(User.organization_id == existing.id)).all()
        return {"organization_id": existing.id, "users": {u.full_name: u.id for u in users}, "created": False}

    org = Organization(name=org_name, plan=Plan.FREE)
    db.add(org)
    db.flush()

    be = Entity(organization_id=org.id, name="CashLens Demo Belgium SA", country="BE")
    fr = Entity(organization_id=org.id, name="CashLens Demo France SAS", country="FR")
    alice = User(organization_id=org.id, email=f"alice@{email_domain}", full_name="Alice Martin", role="admin")
    bob = User(organization_id=org.id, email=f"bob@{email_domain}", full_name="Bob Dupont", role="member")
    db.add_all([be, fr, alice, bob])
    db.flush()

    db.add_all(
        [
            Membership(user_id=alice.id, entity_id=be.id),
            Membership(user_id=alice.id, entity_id=fr.id),
            Membership(user_id=bob.id, entity_id=fr.id),
            Card(organization_id=org.id, entity_id=be.id, holder_user_id=alice.id, label="Visa Alice BE", last4="4821"),
            Card(organization_id=org.id, entity_id=fr.id, holder_user_id=alice.id, label="Mastercard Alice FR", last4="7310"),
            CostCenter(organization_id=org.id, entity_id=be.id, name="Département IT", kind="department"),
            CostCenter(organization_id=org.id, entity_id=fr.id, name="Projet Lancement FR", kind="project"),
            *[Category(organization_id=org.id, name=name) for name in CATEGORIES],
        ]
    )
    db.commit()
    return {
        "organization_id": org.id,
        "entities": {"BE": be.id, "FR": fr.id},
        "users": {alice.full_name: alice.id, bob.full_name: bob.id},
        "created": True,
    }
