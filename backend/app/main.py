from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import get_settings
from app.core.errors import register_error_handlers
from app.routers import ai, auth, categories, dashboard, invoices, organization, planning, privacy, reconciliations, transactions

settings = get_settings()

app = FastAPI(
    title=settings.app_name,
    version="0.2.0",
    description=(
        "API CashLens — contrat du frontend (docs/partie-b/CONTRATS_API.md) : JSON en camelCase, montants en centimes, "
        "pourcentages en points de base, authentification `Authorization: Bearer <jeton>` (POST /auth/login)."
    ),
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,  # jeton Bearer, pas de cookie
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept", "X-Simulate-Error"],
)
register_error_handlers(app)

for r in (
    auth.router,
    organization.router,
    categories.router,
    invoices.router,
    transactions.router,
    reconciliations.router,
    planning.router,
    ai.router,
    dashboard.router,
    privacy.router,
):
    app.include_router(r, prefix=settings.api_prefix)


@app.get("/health", tags=["Système"])
def health():
    return {"status": "ok", "environment": settings.environment, "ai_mode": settings.ai_mode}
