# CashLens — Backend (FastAPI + PostgreSQL + OpenRouter)

API qui sert le frontend Vue en mode `http`. Elle respecte **le contrat du frontend** :
[`docs/partie-b/CONTRATS_API.md`](../docs/partie-b/CONTRATS_API.md) et les types de `frontend/src/domain/`.

> L'IA propose, le serveur vérifie et calcule, l'humain valide. Détails : [docs/IA.md](docs/IA.md)

## Démarrage rapide (local)

```bash
cd backend
python -m venv .venv && source .venv/bin/activate      # Windows : .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env                                     # AI_MODE=mock : aucun crédit consommé

docker compose up -d db                                  # PostgreSQL local
alembic upgrade head                                     # crée les tables
python -m scripts.seed_demo                              # jeu de démo (le même que le frontend)
uvicorn app.main:app --reload                            # http://localhost:8000/docs
```

Puis le frontend branché sur cette API :

```bash
cd frontend
# .env.local :  VITE_API_MODE=http   et   VITE_API_BASE_URL=http://localhost:8000/api/v1
npm run dev
```

Comptes de démo (mot de passe `DEMO_PASSWORD`, `demo` par défaut) :

| Rôle | E-mail |
|---|---|
| admin | alice.admin@cashlens-demo.test |
| finance | bruno.comptable@cashlens-demo.test |
| manager (Belgique) | chloe.manager@cashlens-demo.test |
| manager (France) | david.manager@cashlens-demo.test |
| member (2 entités) | emma.collab@cashlens-demo.test |
| member (France) | farid.collab@cashlens-demo.test |

Le seed reprend **exactement** le jeu du frontend (`frontend/src/mocks/dataset`), avec les mêmes identifiants
(`inv-001`, `tx-be-101`, `ent-be`…) : le mode `http` affiche les mêmes chiffres que le mode `mock`, dont
l'exemple obligatoire (3 000 € payés par Alice avec la carte belge, 60 % Belgique / 40 % Projet France).

## Conventions (contrat frontend)

- Préfixe `/api/v1`, JSON en **camelCase**.
- Montants en **centimes entiers** (`amountCents: 300000` = 3 000,00 €), pourcentages et taux en **points de base**
  (`percentBp: 6000` = 60 %). Le serveur recalcule tout montant dérivé (totaux de facture, allocations au plus grand reste).
- Authentification : `POST /auth/login` → `{ token, user, expiresAt }`, puis `Authorization: Bearer <token>`.
- Erreurs : `{"error": {"code", "message", "details": [{"field", "message"}]}}` avec les codes
  `INVALID_FILE`, `AI_UNAVAILABLE`, `AI_QUOTA_EXCEEDED`, `UNAUTHENTICATED`, `FORBIDDEN`, `NOT_FOUND`, `CONFLICT`,
  `VALIDATION_ERROR`, `SERVER_ERROR`.
- Droits : même matrice rôles → permissions que `frontend/src/domain/permissions.ts`, appliquée côté serveur
  (403). Une ressource d'une autre organisation ou hors du périmètre de l'utilisateur répond 404.
- Horloge : `DEMO_TODAY` fige « aujourd'hui » comme le frontend (2026-11-20) ; vide = vraie date.

## Routes

Toutes sous `/api/v1` (documentation interactive : `/docs`).

| Domaine | Routes |
|---|---|
| Auth | `POST /auth/login`, `POST /auth/signup`, `GET /auth/session`, `POST /auth/logout` |
| Organisation | `GET /organization`, `GET /entities`, `GET /users`, `GET /users/{id}`, `GET /suppliers` |
| Référentiels | `GET/POST /categories`, `PUT/DELETE /categories/{id}`, `GET/POST /cost-centers`, `PUT /cost-centers/{id}`, `GET/POST /cards`, `GET/PUT /cards/{id}` |
| Factures | `GET/POST /invoices`, `GET/PUT /invoices/{id}`, `POST /invoices/{id}/reject`, `POST /invoices/{id}/validate`, `GET /invoices/{id}/document`, `POST /invoices/import-pdf`, `POST /invoice-drafts/{id}/confirm` |
| Transactions | `GET /transactions`, `GET/PATCH /transactions/{id}`, `GET /transactions/missing-receipts`, `GET /bank-accounts`, `GET /import-batches`, `POST /transactions/import-csv`, `POST /transactions/import-csv/preview` |
| Allocations | `GET /allocations`, `PUT /transactions/{id}/allocations` |
| Rapprochements | `GET/POST /reconciliations`, `POST /reconciliations/suggest`, `POST /reconciliations/{id}/confirm`, `POST /reconciliations/{id}/reject` |
| Budgets | `GET/POST /budgets`, `GET/PUT/DELETE /budgets/{id}`, `GET /subscriptions`, `GET /due-items` |
| IA | `GET /ai/insights`, `POST /ai/insights/analyze`, `POST /ai/insights/{id}/dismiss`, `POST /ai/insights/{id}/resolve`, `GET /ai/usage/summary`, `GET /ai/usage` |
| Tableau de bord | `GET /dashboard/summary` |
| RGPD | `POST /privacy/export`, `GET/POST /privacy/deletion-requests` |
| Système | `GET /health` (hors préfixe, healthcheck Coolify) |

Choix faits là où le contrat laissait de la place :

- **Import PDF** : un fournisseur lu dans le PDF et inconnu est créé (le formulaire du frontend exige un
  fournisseur existant) ; l'utilisateur peut en choisir un autre avant de confirmer. Le PDF est conservé et servi
  par `GET /invoices/{id}/document` (authentifié). Les factures du jeu de démo n'ont pas de PDF réel.
- **Suggestions de rapprochement** : règle déterministe identique au frontend (montant, date, fournisseur), sans
  appel au modèle donc sans consommation de quota.
- **Inscription** : le compte rejoint l'organisation de démo (`SIGNUP_ORGANIZATION_ID`) avec le rôle `member`,
  comme dans le frontend ; mot de passe de `PASSWORD_MIN_LENGTH` (8) caractères minimum.
- **Suppression de compte** : pseudonymisation + désactivation (aucune référence orpheline) ; les sessions sont fermées.

## Erreurs IA simulables (démo)

En-tête `X-Simulate-Error` sur l'import PDF et l'analyse IA (désactivable : `ERROR_SIMULATION_ENABLED=false`) :

| Valeur | HTTP | Code |
|---|---|---|
| `ai_timeout` | 503 | `AI_UNAVAILABLE` |
| `ai_invalid_json` | 503 | `AI_UNAVAILABLE` (réponse du modèle inexploitable) |
| `ai_quota` | 429 | `AI_QUOTA_EXCEEDED` |

Un appel IA en échec (réel ou simulé) est journalisé mais **ne consomme pas le quota**.

## Mode IA

- `AI_MODE=mock` : réponses simulées gratuites ; elles lisent réellement le texte des PDF de `samples/factures`
  et de `frontend/public/demo/facture-demo.pdf`. À utiliser en dev et en CI.
- `AI_MODE=live` : appel OpenRouter avec `OPENROUTER_API_KEY` et `OPENROUTER_MODEL`. Le coût réel est enregistré
  (`ai_usage.cost_usd`) ; l'interface affiche le coût **indicatif** de l'offre, comme le frontend.

Avec 1 € de crédit, n'activer `live` que sur la staging finale et la production.

## Déploiement Coolify

1. Ressource **PostgreSQL** dans Coolify, puis copier son URL interne.
2. Ressource **Application** depuis le dépôt GitHub : build pack *Dockerfile*, base directory `/backend`,
   port `8000`, healthcheck `/health`.
3. Variables d'environnement : celles de `.env.example`. `DATABASE_URL` = l'URL interne Postgres
   (`postgres://…` est accepté tel quel), `CORS_ORIGINS=["https://<domaine-du-frontend>"]`, et un vrai `DEMO_PASSWORD`.
4. Au démarrage, le conteneur applique les migrations (`alembic upgrade head`) puis lance l'API.
5. Une fois l'API en ligne, lancer le seed une fois depuis le terminal Coolify : `python -m scripts.seed_demo`.
6. Frontend : build avec `VITE_API_MODE=http` et `VITE_API_BASE_URL=https://<domaine-api>/api/v1`.

## Contrat avec les autres membres

- **Frontend (B)** : aucun changement nécessaire côté frontend ; passer `VITE_API_MODE=http`.
- **Infrastructure / auth (C)** : `app/deps.py:get_current_user` lit un jeton de session opaque (stocké haché dans
  `auth_sessions`). Il peut être remplacé (JWT, SSO…) tant qu'il renvoie un `User` actif : aucune route ne change.

## Tests

```bash
pytest -q                                                       # SQLite en mémoire, IA simulée
TEST_DATABASE_URL=postgresql+psycopg://cashlens:cashlens@localhost:5432/cashlens_test pytest -q
```

La CI GitHub (`.github/workflows/backend.yml`) lance ruff, la migration (aller-retour) et les tests sur PostgreSQL.

## Structure

```
app/
  core/        config, base de données, format d'erreur, horloge, mots de passe et jetons
  models/      structure (organisation, utilisateurs, référentiels), finance, ai, privacy
  schemas/     contrat JSON de l'API (camelCase)
  routers/     auth, organization, categories, invoices, transactions (+ allocations),
               reconciliations, planning (budgets, abonnements, échéances), ai, dashboard, privacy
  services/
    access.py       droits et visibilité (mêmes règles que le frontend)
    finance.py      calcul unique : dépenses payé par / imputé à, budgets, échéances, suggestions
    money.py        centimes, points de base, plus grand reste
    extraction.py   PDF → IA → contrôles serveur → brouillon
    insights.py     règles + IA pour les analyses
    importers/      CSV de transactions
    ai/             client OpenRouter + mock, passerelle (quota, simulation, journal), prompts, usage
  seed.py      jeu de démonstration (identique au frontend)
alembic/       migrations
samples/       factures PDF et relevé CSV fictifs
tests/         règles, client OpenRouter, scénarios API complets
```
