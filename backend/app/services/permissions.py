"""Matrice rôles → permissions : la MÊME que frontend/src/domain/permissions.ts.

Le frontend s'en sert pour l'affichage ; ici elle protège réellement les routes (403 sinon).
"""

ALL = (
    "dashboard:read",
    "invoices:read",
    "invoices:write",
    "invoices:import",
    "transactions:read",
    "transactions:import",
    "transactions:write",
    "cards:read",
    "cards:manage",
    "users:read",
    "users:manage",
    "reconciliations:read",
    "reconciliations:validate",
    "allocations:read",
    "allocations:write",
    "categories:read",
    "categories:manage",
    "cost-centers:read",
    "cost-centers:manage",
    "budgets:read",
    "budgets:manage",
    "subscriptions:read",
    "ai-insights:read",
    "ai-usage:read",
    "settings:manage",
    "privacy:self",
    "privacy:organization",
)

ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "admin": frozenset(ALL),
    "finance": frozenset(p for p in ALL if p not in ("users:manage", "settings:manage", "cards:manage", "privacy:organization")),
    "manager": frozenset(
        (
            "dashboard:read",
            "invoices:read",
            "transactions:read",
            "cards:read",
            "users:read",
            "reconciliations:read",
            "reconciliations:validate",
            "allocations:read",
            "categories:read",
            "cost-centers:read",
            "budgets:read",
            "subscriptions:read",
            "ai-insights:read",
            "privacy:self",
        )
    ),
    "member": frozenset(("dashboard:read", "cards:read", "transactions:read", "privacy:self")),
}


def has_permission(role: str, permission: str) -> bool:
    return permission in ROLE_PERMISSIONS.get(role, frozenset())


def has_full_access(role: str) -> bool:
    """`admin` et `finance` voient toutes les entités de l'organisation."""
    return role in ("admin", "finance")
