"""Configuration lue depuis les variables d'environnement (Coolify) ou un fichier .env (local)."""

from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "CashLens API"
    environment: str = "dev"  # dev | staging | prod
    database_url: str = "postgresql+psycopg://cashlens:cashlens@localhost:5432/cashlens"
    cors_origins: list[str] = ["http://localhost:5173"]
    max_upload_mb: int = 5

    # --- IA (OpenRouter) ---
    ai_mode: str = "mock"  # "mock" = réponses simulées gratuites, "live" = vrai modèle
    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_model: str = "openai/gpt-4o-mini"
    ai_timeout_seconds: float = 30.0
    ai_max_input_chars: int = 12_000  # on tronque les gros PDF pour limiter les tokens

    # --- Quotas IA mensuels par palier (O4) ---
    quota_free_calls: int = 20
    quota_free_tokens: int = 50_000
    quota_pro_calls: int = 300
    quota_pro_tokens: int = 1_000_000

    # --- Erreurs simulables (O5) : en-tête X-Simulate-Error ---
    error_simulation_enabled: bool = True

    @field_validator("database_url")
    @classmethod
    def _use_psycopg_driver(cls, url: str) -> str:
        # Coolify fournit « postgres://… » ; SQLAlchemy attend « postgresql+psycopg://… »
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                return "postgresql+psycopg://" + url[len(prefix) :]
        return url


@lru_cache
def get_settings() -> Settings:
    return Settings()
