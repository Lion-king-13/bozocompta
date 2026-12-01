from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import get_settings
from app.core.errors import register_error_handlers
from app.routers import ai, categories, invoices, reconciliations, transactions

settings = get_settings()

app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    description="API CashLens — partie Finances & IA (factures, transactions, rapprochements, allocations, conseils IA).",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
register_error_handlers(app)

for r in (invoices.router, transactions.router, reconciliations.router, categories.router, ai.router):
    app.include_router(r, prefix="/api")


@app.get("/health", tags=["Système"])
def health():
    return {"status": "ok", "environment": settings.environment, "ai_mode": settings.ai_mode}
