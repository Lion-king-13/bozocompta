"""Horloge de l'application.

Le frontend fige « aujourd'hui » (DEMO_TODAY) pour que la démo donne toujours les mêmes chiffres.
Si DEMO_TODAY est défini, le backend utilise la même date ; sinon la vraie date du jour.
Ne jamais appeler date.today() / datetime.now() ailleurs dans un calcul métier.
"""

from datetime import UTC, date, datetime

from app.core.config import get_settings


def today() -> date:
    return get_settings().demo_today or datetime.now(UTC).date()


def now() -> datetime:
    real = datetime.now(UTC)
    demo = get_settings().demo_today
    return datetime.combine(demo, real.timetz()) if demo else real


def current_month() -> str:
    return today().strftime("%Y-%m")
