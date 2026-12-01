"""Configuration lue depuis les variables d'environnement (Coolify) ou un fichier .env (local)."""

from datetime import date
from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "CashLens API"
    environment: str = "dev"  # dev | staging | prod
    database_url: str = "postgresql+psycopg://cashlens:cashlens@localhost:5432/cashlens"
    cors_origins: list[str] = ["http://localhost:5173", "http://localhost:4173"]
    api_prefix: str = "/api/v1"

    # --- Fichiers importés (contrat avec le frontend : 5 Mo PDF, 1 Mo CSV) ---
    max_pdf_bytes: int = 5 * 1024 * 1024
    max_csv_bytes: int = 1024 * 1024

    # --- Sessions ---
    session_hours: int = 12
    password_min_length: int = 8

    # --- Démo ---
    # Horloge de démonstration : le frontend fige « aujourd'hui » au 2026-11-20 (DEMO_TODAY).
    # Vide = vraie date du jour.
    demo_today: date | None = None
    # Mot de passe des comptes du jeu de démo (seed). À changer hors démo.
    demo_password: str = "demo"
    # Organisation rejointe par un compte créé via /auth/signup (comme la démo du frontend).
    signup_organization_id: str = "org-lumen"

    # --- IA (OpenRouter) ---
    ai_mode: str = "mock"  # "mock" = réponses simulées gratuites, "live" = vrai modèle
    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_model: str = "openai/gpt-4o-mini"
    ai_timeout_seconds: float = 30.0
    ai_max_input_chars: int = 12_000  # on tronque les gros PDF pour limiter les tokens

    # --- Quotas IA mensuels par offre (tokens), identiques à frontend/src/config/plans.ts ---
    quota_essentiel_tokens: int = 200_000
    quota_pro_tokens: int = 1_000_000
    # Coût INDICATIF affiché (centimes par million de tokens), comme le frontend.
    ai_cost_per_million_tokens_cents: int = 300

    # --- Erreurs simulables : en-tête X-Simulate-Error ---
    error_simulation_enabled: bool = True

    @field_validator("database_url")
    @classmethod
    def _use_psycopg_driver(cls, url: str) -> str:
        # Coolify fournit « postgres://… » ; SQLAlchemy attend « postgresql+psycopg://… »
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                return "postgresql+psycopg://" + url[len(prefix) :]
        return url

    @field_validator("demo_today", mode="before")
    @classmethod
    def _empty_is_none(cls, value):
        return None if value == "" else value


@lru_cache
def get_settings() -> Settings:
    return Settings()
