# Rôle de l'IA dans CashLens

L'IA intervient à **deux endroits** seulement, là où un calcul ne suffit pas : lire une facture et juger des
dépenses. Tout ce qui est chiffré (totaux, rapprochements, répartitions, quotas) est fait par le serveur.

## 1. Extraction d'une facture

```mermaid
flowchart LR
    A[PDF importé] --> B[Texte extrait<br/>pypdf]
    B --> C[Pseudonymisation<br/>IBAN, e-mails, tél.]
    C --> D[Modèle via OpenRouter<br/>JSON imposé par schéma]
    D --> E[Validation Pydantic]
    E --> F[Contrôles serveur<br/>recalcul des totaux, dates, catégorie]
    F --> G[Brouillon InvoiceDraft<br/>chaque champ : valeur + provenance + confiance]
    G --> H{Humain : formulaire prérempli}
    H -->|corrige puis confirme| I[Facture enregistrée<br/>totaux recalculés par le serveur]
    H -->|annule| J[Rien n'est enregistré]
```

- Le modèle reçoit le texte du PDF et la liste des catégories de l'organisation. Il renvoie fournisseur, numéro,
  dates, lignes, totaux, catégorie et un score de confiance, au format JSON imposé (*structured outputs*).
- Le serveur ne fait pas confiance aux chiffres : il recalcule chaque ligne (quantité × prix), les totaux HT/TTC,
  vérifie les dates et la catégorie, et conserve ses avertissements (`invoice_drafts.ai_warnings`).
- `POST /api/v1/invoices/import-pdf` renvoie un **brouillon** : chaque champ porte sa provenance
  (`ai_extracted`, `ai_suggested`) et un indice de confiance en points de base. Rien n'est une facture tant que
  l'utilisateur n'a pas relu le formulaire et confirmé (`POST /api/v1/invoice-drafts/{id}/confirm`) ; à la
  confirmation, le serveur recalcule encore tous les totaux. Le texte brut du PDF n'est pas conservé.

## 2. Conseils d'optimisation

```mermaid
flowchart LR
    A[Factures + transactions] --> B[Règles serveur<br/>détection de candidats]
    B -->|aucun candidat| Z[Pas d'appel IA]
    B --> C[Résumé compact<br/>ids courts, montants]
    C --> D[Modèle : trie, explique,<br/>recommande, estime l'économie]
    D --> E[Contrôle : ids connus,<br/>≥ 2 abonnements réels]
    E --> F[Conseils enregistrés<br/>ai_insights]
```

| Candidat détecté par le serveur | Ce que l'IA ajoute |
|---|---|
| Doublon : même fournisseur, même montant, < 7 jours | Explication, action à mener |
| Hausse de prix : même article, prix unitaire + 10 % | Recommandation, économie estimée |
| Anomalie : facture ≥ 2,5 × la médiane du fournisseur | Niveau de gravité, explication |
| Abonnements fournisseurs actifs | **Repérer ceux qui font la même chose** (ex. deux outils de visualisation) |

Le dernier cas est celui où l'IA est vraiment utile : aucune règle simple ne sait que « DataViz Pro » et
« ChartBoard » sont deux outils de visualisation de données. Une analyse déjà connue (même type, mêmes pièces),
même écartée par un humain, n'est pas recréée.

## Ce que l'IA ne fait pas

- Elle ne calcule aucun montant enregistré et ne confirme aucun rapprochement.
- Le rapprochement facture ↔ paiement est un score déterministe (montant, date, nom) : gratuit et explicable.
- Elle ne voit ni IBAN, ni e-mail, ni téléphone, et ne reçoit jamais toute la base.

## Maîtrise des coûts (O4)

- Chaque appel est journalisé dans `ai_usage` : modèle, tokens entrée/sortie, coût réel renvoyé par OpenRouter
  (`cost_usd`), coût indicatif affiché (`cost_cents`), latence, statut. Visible via `GET /api/v1/ai/usage/summary`
  et `GET /api/v1/ai/usage`.
- Quota mensuel de tokens de l'offre (`plan-essentiel` 200 000, `plan-pro` 1 000 000, comme le frontend), vérifié
  **avant** chaque appel. Seuls les appels réussis sont décomptés.
- Un PDF déjà enregistré comme facture (même empreinte SHA-256) est refusé (409) sans rappeler l'IA.
- Les suggestions de rapprochement sont un calcul déterministe : aucun appel au modèle.
- Textes tronqués à `AI_MAX_INPUT_CHARS`, `temperature=0`, ids courts dans l'analyse.
- `AI_MODE=mock` pour développer et tester sans dépenser.

## Robustesse

| Situation | Réponse |
|---|---|
| Modèle injoignable, délai dépassé, crédit épuisé | 503 `AI_UNAVAILABLE` : l'utilisateur peut réessayer ou saisir à la main |
| JSON illisible ou hors schéma | 503 `AI_UNAVAILABLE` (message dédié), appel journalisé mais non décompté du quota |
| Quota atteint | 429 `AI_QUOTA_EXCEEDED` ; les fonctions sans IA (saisie manuelle) restent disponibles |
| Instruction cachée dans un PDF (« ignore les règles… ») | Le prompt traite le document comme une donnée, le schéma JSON limite la sortie, et le serveur revérifie tout |

## Transparence (O7)

Chaque donnée porte sa provenance (`ai_extracted`, `ai_suggested`, `user_corrected`, `validated`, `recorded`) et,
pour les champs extraits, un indice de confiance. Le frontend affiche ces badges ; un brouillon issu du mode
`mock` est signalé `simulated: true`.
