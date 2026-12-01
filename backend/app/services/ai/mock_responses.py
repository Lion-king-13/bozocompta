"""Réponses simulées (AI_MODE=mock). Une fonction par schéma, nommée comme lui.

Le mock imite le modèle à partir du texte reçu : il marche sur les PDF de `samples/factures`
et permet à toute l'équipe de développer et de tester sans consommer le crédit OpenRouter.
"""

import json
import re

_CATEGORY_KEYWORDS = {
    "Matériel informatique": ("ordinateur", "portable", "écran", "clavier", "serveur", "matériel"),
    "Logiciels & cloud": ("abonnement", "licence", "cloud", "stockage", "saas", "visio", "logiciel", "hébergement"),
    "Déplacements & repas": ("train", "hôtel", "hotel", "vol", "taxi", "billet", "restaurant", "repas", "nuitée"),
    "Fournitures": ("papier", "fournitures", "stylo", "cartouche", "classeur", "ramette"),
    "Télécom": ("forfait", "mobile", "fibre", "téléphon"),
    "Honoraires": ("conseil", "honoraires", "juridique"),
    "Logistique": ("livraison", "transport"),
    "Marketing": ("visuel", "campagne", "publicité", "marketing"),
}

_FUNCTION_KEYWORDS = {
    "visioconférence": ("visio", "meet", "talk", "zoom", "réunion", "conference"),
    "visualisation de données": ("dataviz", "chart", "visualisation", "dashboard", "tableau de bord"),
    "stockage en ligne": ("stockage", "cloud", "drive", "box"),
}


def _num(raw: str | None) -> float | None:
    if raw is None:
        return None
    return float(raw.replace(" ", "").replace(",", "."))


def _find(pattern: str, text: str) -> str | None:
    m = re.search(pattern, text, re.I | re.M)
    return m.group(1).strip() if m else None


def invoice_extraction(user: str) -> dict:
    allowed = [c.strip() for c in (_find(r"Catégories autorisées\s*:\s*(.+)", user) or "").split(",") if c.strip()]
    doc = user.split("<document>", 1)[-1]

    lines = [
        {
            "description": m.group(1).strip(),
            "quantity": _num(m.group(2)),
            "unit_price": _num(m.group(3)),
            "amount": _num(m.group(4)),
            "tax_rate": _num(m.group(5)),
        }
        for m in re.finditer(r"^-\s*(.+?)\s*\|\s*([\d.,]+)\s*\|\s*([\d.,]+)\s*\|\s*([\d.,]+)\s*\|\s*([\d.,]+)\s*%", doc, re.M)
    ]
    # Second gabarit (facture de démo du frontend) : « Libellé ...... 45,00 EUR HT » et « TVA 21 % ...... 9,45 EUR »
    vat_rate = _num(_find(r"^TVA\s*([\d.,]+)\s*%", doc))
    if not lines:
        lines = [
            {"description": m.group(1).strip(), "quantity": None, "unit_price": None, "amount": _num(m.group(2)), "tax_rate": vat_rate}
            for m in re.finditer(r"^(?!Total)(.+?)\s*\.{3,}\s*([\d.,]+)\s*EUR HT", doc, re.M)
        ]
    lowered = doc.lower()
    category = None
    for name, words in _CATEGORY_KEYWORDS.items():
        if name in allowed and any(w in lowered for w in words):
            category = name
            break

    supplier = _find(r"Fournisseur\s*:\s*(.+)", doc)
    if supplier:
        supplier = re.sub(r"\s*\(fictif\)\s*$", "", supplier, flags=re.I)
    total = _num(_find(r"Total TTC[\s.:]*([\d.,]+)", doc))
    return {
        "supplier_name": supplier,
        "invoice_number": _find(r"N(?:°|o|um[ée]ro)\s*(?:de\s+)?(?:facture)?\s*:\s*(\S+)", doc),
        "invoice_date": _find(r"^Date\s*:\s*(\d{4}-\d{2}-\d{2})", doc),
        "due_date": _find(r"[ÉE]ch[ée]ance\s*:\s*(\d{4}-\d{2}-\d{2})", doc),
        "currency": _find(r"Devise\s*:\s*([A-Z]{3})", doc) or "EUR",
        "lines": lines,
        "total_excl_tax": _num(_find(r"Total HT[\s.:]*([\d.,]+)", doc)),
        "total_tax": _num(_find(r"Montant TVA\s*:\s*([\d.,]+)", doc) or _find(r"^TVA\s*[\d.,]+\s*%[\s.:]*([\d.,]+)", doc)),
        "total_incl_tax": total,
        "category": category,
        "confidence": 0.92 if supplier and total else 0.4,
    }


def spending_insights(user: str) -> dict:
    candidates = json.loads(user.split("Candidats :", 1)[1])
    out = []
    for c in candidates:
        if c["type"] == "duplicate":
            numbers = " et ".join(i["number"] or "?" for i in c["invoices"])
            out.append(
                _item(
                    c["id"],
                    "warning",
                    f"Doublon probable : {c['supplier']}",
                    f"Deux factures de {c['amount']:.2f} € ({numbers}) à quelques jours d'intervalle.",
                    "Vérifiez auprès du fournisseur avant paiement et rejetez la facture en double.",
                    None,
                    [i["id"] for i in c["invoices"]],
                )
            )
        elif c["type"] == "price_increase":
            delta = (c["latest"]["unit_price"] - c["previous"]["unit_price"]) * c["latest"].get("quantity", 1)
            out.append(
                _item(
                    c["id"],
                    "warning",
                    f"Hausse de prix chez {c['supplier']} (+{c['increase_pct']} %)",
                    f"« {c['item']} » est passé de {c['previous']['unit_price']:.2f} € à {c['latest']['unit_price']:.2f} € par unité.",
                    "Demandez la justification de la hausse ou comparez avec un autre fournisseur.",
                    round(delta, 2),
                    [c["previous"]["invoice"], c["latest"]["invoice"]],
                )
            )
        elif c["type"] == "anomaly":
            out.append(
                _item(
                    c["id"],
                    "critical",
                    f"Montant inhabituel chez {c['supplier']}",
                    f"{c['amount']:.2f} € alors que la médiane habituelle est de {c['usual_median']:.2f} €.",
                    "Contrôlez le détail de la facture avant de la valider.",
                    None,
                    [c["invoice"]],
                )
            )
        elif c["type"] == "subscriptions_review":
            groups: dict[str, list[dict]] = {}
            for s in c["subscriptions"]:
                text = f"{s['merchant']} {s.get('description') or ''}".lower()
                for function, words in _FUNCTION_KEYWORDS.items():
                    if any(w in text for w in words):
                        groups.setdefault(function, []).append(s)
                        break
            for function, subs in groups.items():
                if len(subs) < 2:
                    continue
                subs.sort(key=lambda s: s["monthly_amount"])
                names = ", ".join(s["merchant"] for s in subs)
                saving = sum(s["monthly_amount"] for s in subs[:-1])
                out.append(
                    _item(
                        c["id"],
                        "info",
                        f"Outils de {function} en double",
                        f"{names} sont payés chaque mois et semblent remplir la même fonction.",
                        f"Gardez un seul outil de {function} et résiliez les autres.",
                        round(saving, 2),
                        [s["id"] for s in subs],
                    )
                )
    return {"insights": out}


def _item(cid, severity, title, explanation, recommendation, saving, related):
    return {
        "candidate_id": cid,
        "keep": True,
        "severity": severity,
        "title": title,
        "explanation": explanation,
        "recommendation": recommendation,
        "estimated_monthly_saving": saving,
        "related_ids": related,
    }
