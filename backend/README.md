# CashLens — Backend (partie A : Finances & IA)

API FastAPI + PostgreSQL + OpenRouter. Elle transforme une facture PDF ou un relevé CSV **fictifs** en données
vérifiées : extraction IA, contrôles serveur, validation humaine, rapprochement, répartition et conseils IA.

> L'IA propose, le serveur vérifie et calcule, l'humain valide.
> Détails : [docs/IA.md](docs/IA.md)

## Démarrage rapide (local)

```bash
cd backend
python -m venv .venv && source .venv/bin/activate      # Windows : .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env                                     # AI_MODE=mock par défaut : aucun crédit consommé

docker compose up -d db                                  # PostgreSQL local
alembic upgrade head                                     # crée les tables
python -m scripts.seed_demo                              # données fictives, affiche les X-User-Id
uvicorn app.main:app --reload
```

Documentation interactive : http://localhost:8000/docs. Ajoutez l'en-tête `X-User-Id` (affiché par le seed) à
chaque requête.

## Scénario de démo (curl)

```bash
U=<X-User-Id d'Alice>; BE=<id entité BE>
curl -H "X-User-Id: $U" -F entity_id=$BE -F file=@samples/factures/technova_2026-11-03.pdf localhost:8000/api/invoices/upload
curl -H "X-User-Id: $U" -F file=@samples/transactions_demo.csv localhost:8000/api/transactions/import
curl -H "X-User-Id: $U" localhost:8000/api/reconciliations                  # suggestions à confirmer
curl -X POST -H "X-User-Id: $U" localhost:8000/api/ai/insights/generate     # conseils IA
curl -H "X-User-Id: $U" localhost:8000/api/ai/usage                         # tokens, coût, quota
```

Les PDF de `samples/factures` sont générés par `python -m scripts.make_demo_pdfs` : doublon TechNova,
hausse de prix CloudBox (+15 %), deux outils de visio redondants, facture d'hôtel pour l'entité FR.

## Routes

| Méthode | Route | Rôle |
|---|---|---|
| POST | `/api/invoices/upload` | Import PDF → extraction IA → statut `pending_review` |
| GET | `/api/invoices`, `/api/invoices/{id}` | Liste / détail (avec avertissements et modèle IA) |
| POST | `/api/invoices/{id}/validate` | Contrôle humain, corrections facultatives (totaux recalculés) |
| POST | `/api/invoices/{id}/reject` | Rejet |
| DELETE | `/api/invoices/{id}` | Suppression définitive (RGPD) |
| GET/PUT | `/api/invoices/{id}/allocations` | Répartition analytique (somme = 100 %) |
| POST | `/api/transactions/import` | Import CSV (anti-doublon) + suggestions de rapprochement |
| GET | `/api/transactions` | Filtres entité, carte, période |
| GET | `/api/reconciliations` | Suggestions (par défaut `suggested`) |
| POST | `/api/reconciliations/{id}/confirm` ou `/reject` | Décision humaine |
| GET/POST | `/api/categories` | Catégories de l'organisation |
| POST | `/api/ai/insights/generate` | Analyse IA : doublons, hausses, anomalies, abonnements redondants |
| GET/PATCH | `/api/ai/insights` | Conseils enregistrés, statut `open` / `dismissed` / `done` |
| GET | `/api/ai/usage` | Consommation du mois : appels, tokens, coût, quota du palier |
| GET | `/health` | Healthcheck Coolify |

## Erreurs

Toutes les erreurs ont la même forme : `{"error": {"code", "message", "details"}}`.

Erreurs simulables (O5) via l'en-tête `X-Simulate-Error`, sur l'import PDF et l'analyse IA :

| Valeur | Code HTTP | Code | Propriétaire |
|---|---|---|---|
| `ai_timeout` | 503 | `AI_UNAVAILABLE` | A |
| `ai_invalid_json` | 502 | `AI_INVALID_RESPONSE` | A |
| `ai_quota` | 429 | `AI_QUOTA_EXCEEDED` | A |
| (accès à une autre organisation) | 403/404 | — | C |

Les erreurs simulées ne consomment pas le quota. Pour la démo, utilisez un PDF pas encore importé (sinon
`DUPLICATE_FILE` répond avant l'IA).

## Mode IA

- `AI_MODE=mock` : réponses simulées gratuites (fonctionne sur les PDF de démo). À utiliser en dev et en CI.
- `AI_MODE=live` : appel OpenRouter avec `OPENROUTER_API_KEY` et `OPENROUTER_MODEL`. Le coût réel de chaque
  appel est lu dans la réponse d'OpenRouter et enregistré dans `ai_usage`.

Avec 1 € de crédit, n'activer `live` que sur la staging finale et la production.

## Déploiement Coolify

1. Ressource **PostgreSQL** dans Coolify, puis copier son URL interne.
2. Ressource **Application** depuis le dépôt GitHub : build pack *Dockerfile*, base directory `/backend`,
   port `8000`, healthcheck `/health`.
3. Variables d'environnement : celles de `.env.example`. `DATABASE_URL` = l'URL interne Postgres
   (`postgres://…` est accepté tel quel) et `CORS_ORIGINS=["https://<domaine-du-frontend>"]`.
4. Au démarrage, le conteneur applique les migrations (`alembic upgrade head`) puis lance l'API.
5. Une fois l'API en ligne, lancer le seed une fois depuis le terminal Coolify : `python -m scripts.seed_demo`.

## Contrat avec les autres membres

- **C (auth / structure)** : `app/models/structure.py` et `app/seed.py` sont des versions minimales à reprendre.
  `app/deps.py:get_context` lit l'en-tête temporaire `X-User-Id` : C le remplace par le JWT en gardant la
  signature `RequestContext(user_id, organization_id, role, plan)`. Les quotas lisent `Organization.plan`.
- **B (frontend)** : le contrat est l'OpenAPI (`/openapi.json`) ; générer le client TypeScript avec
  `npx openapi-typescript http://localhost:8000/openapi.json -o src/api/schema.ts`. Les montants sont des
  chaînes décimales (`"3000.00"`). Chaque objet produit par l'IA porte `ai_generated`, `ai_model` et, pour les
  factures, `ai_confidence` et `ai_warnings` à afficher pendant la validation.

## Tests

```bash
pytest -q                                                       # SQLite en mémoire, IA simulée
TEST_DATABASE_URL=postgresql+psycopg://cashlens:cashlens@localhost:5432/cashlens_test pytest -q
```

La CI GitHub (`.github/workflows/backend.yml`) lance ruff, la migration et les tests sur PostgreSQL.

## Structure

```
app/
  core/        config, base de données, format d'erreur
  models/      structure.py (C), finance.py (A), ai.py (A)
  schemas/     contrat de l'API
  routers/     invoices, transactions, reconciliations, categories, ai
  services/
    ai/        client OpenRouter + mock, gateway (quota, simulation, journal), prompts, usage
    extraction.py   PDF → IA → contrôles serveur
    matching.py     rapprochement facture ↔ paiement
    allocation.py   répartition 60/40 sans double dépense
    insights.py     règles + IA pour les conseils
    importers/      CSV de transactions
alembic/       migrations
samples/       factures PDF et relevé CSV fictifs
tests/         règles, client OpenRouter, scénario API complet
```
