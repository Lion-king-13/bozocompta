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
    F --> G[Facture « à valider »<br/>+ avertissements]
    G --> H{Humain}
    H -->|valide / corrige| I[Facture validée]
    H -->|rejette| J[Facture rejetée]
```

- Le modèle reçoit le texte du PDF et la liste des catégories de l'organisation. Il renvoie fournisseur, numéro,
  dates, lignes, totaux, catégorie et un score de confiance, au format JSON imposé (*structured outputs*).
- Le serveur ne fait pas confiance aux chiffres : il recalcule chaque ligne (quantité × prix), les totaux HT/TTC,
  vérifie les dates et la catégorie, et produit des avertissements (`ai_warnings`) affichés pendant la validation.
- Rien n'est définitif tant qu'un humain n'a pas validé. Après validation, le texte brut du PDF est effacé.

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
| Abonnements mensuels récurrents | **Repérer ceux qui font la même chose** (ex. deux outils de visio) |

Le dernier cas est celui où l'IA est vraiment utile : aucune règle simple ne sait que « MeetNow » et
« TalkSpace » sont deux outils de visioconférence.

## Ce que l'IA ne fait pas

- Elle ne calcule aucun montant enregistré et ne confirme aucun rapprochement.
- Le rapprochement facture ↔ paiement est un score déterministe (montant, date, nom) : gratuit et explicable.
- Elle ne voit ni IBAN, ni e-mail, ni téléphone, et ne reçoit jamais toute la base.

## Maîtrise des coûts (O4)

- Chaque appel est journalisé dans `ai_usage` : modèle, tokens entrée/sortie, coût réel renvoyé par OpenRouter,
  latence, statut. Visible via `GET /api/ai/usage`.
- Quota mensuel par palier (`free` / `pro`) en appels et en tokens, vérifié **avant** chaque appel.
- Un fichier déjà importé (même empreinte SHA-256) est refusé sans rappeler l'IA.
- Textes tronqués à `AI_MAX_INPUT_CHARS`, `temperature=0`, ids courts dans l'analyse.
- `AI_MODE=mock` pour développer et tester sans dépenser.

## Robustesse

| Situation | Réponse |
|---|---|
| Modèle injoignable, délai dépassé, crédit épuisé | 503 `AI_UNAVAILABLE` : l'utilisateur peut réessayer ou saisir à la main |
| JSON illisible ou hors schéma | 502 `AI_INVALID_RESPONSE`, tokens quand même comptés |
| Quota atteint | 429 `AI_QUOTA_EXCEEDED`, avec la date de remise à zéro |
| Instruction cachée dans un PDF (« ignore les règles… ») | Le prompt traite le document comme une donnée, le schéma JSON limite la sortie, et le serveur revérifie tout |

## Transparence (O7)

Chaque facture et chaque conseil indiquent `ai_generated`, le modèle utilisé et, pour les factures, la
confiance et les avertissements. L'interface doit afficher « Proposé par l'IA » tant qu'un humain n'a pas validé.
