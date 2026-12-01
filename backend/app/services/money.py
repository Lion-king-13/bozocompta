"""Calculs monétaires en ENTIERS (centimes, points de base) — mêmes règles que frontend/src/core/money.

Aucun flottant : 1 % = 100 points de base, 100 % = 10 000.
"""

import calendar
from datetime import date, timedelta

FULL_PERCENT_BP = 10_000


def divide_rounded(numerator: int, denominator: int) -> int:
    """Division entière arrondie au plus proche, moitié loin de zéro (arrondi commercial)."""
    if denominator <= 0:
        raise ValueError("diviseur > 0 attendu")
    sign = -1 if numerator < 0 else 1
    quotient, remainder = divmod(abs(numerator), denominator)
    return sign * (quotient + 1 if remainder * 2 >= denominator else quotient)


def apply_rate(amount_cents: int, rate_bp: int) -> int:
    """Montant × taux (points de base), arrondi au centime. Ex. TVA d'une ligne."""
    return divide_rounded(amount_cents * rate_bp, FULL_PERCENT_BP)


def allocate_by_weights(total: int, weights: list[int]) -> list[int]:
    """Répartit `total` selon des poids entiers sans perdre de centime (méthode du plus grand reste ;
    à reste égal, le centime va aux premières lignes)."""
    if not weights or any(w < 0 for w in weights) or sum(weights) == 0:
        raise ValueError("poids invalides")
    weight_sum = sum(weights)
    sign = -1 if total < 0 else 1
    abs_total = abs(total)
    shares = []
    for index, w in enumerate(weights):
        base, remainder = divmod(abs_total * w, weight_sum)
        shares.append([index, base, remainder])
    leftover = abs_total - sum(s[1] for s in shares)
    for share in sorted(shares, key=lambda s: (-s[2], s[0])):
        if leftover == 0:
            break
        share[1] += 1
        leftover -= 1
    return [sign * s[1] for s in shares]


def allocate_by_percentages(total: int, percentages_bp: list[int]) -> list[int]:
    if sum(percentages_bp) != FULL_PERCENT_BP:
        raise ValueError("La somme des pourcentages doit faire 100 %")
    return allocate_by_weights(total, percentages_bp)


def ratio_bp(part: int, total: int) -> int:
    """part / total en points de base (arrondi commercial)."""
    if total == 0:
        return 0
    sign = (1 if part >= 0 else -1) * (1 if total > 0 else -1)
    if part == 0:
        return 0
    return sign * divide_rounded(abs(part) * FULL_PERCENT_BP, abs(total))


def format_cents(amount_cents: int) -> str:
    """Format français « 1 234,56 € » (comme Intl.NumberFormat('fr-BE'))."""
    sign = "-" if amount_cents < 0 else ""
    units, cents = divmod(abs(amount_cents), 100)
    grouped = f"{units:,}".replace(",", " ")
    return f"{sign}{grouped},{cents:02d} €"


def add_days(d: date, days: int) -> date:
    return d + timedelta(days=days)


def add_months(d: date, months: int) -> date:
    """Ajoute des mois en restant sur le dernier jour du mois si besoin (31/01 + 1 mois → 28/02)."""
    month_index = d.month - 1 + months
    year, month = d.year + month_index // 12, month_index % 12 + 1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1]))


def month_range(month: str) -> tuple[date, date]:
    """Premier et dernier jour d'un mois « AAAA-MM »."""
    year, m = (int(p) for p in month.split("-"))
    return date(year, m, 1), date(year, m, calendar.monthrange(year, m)[1])
