import os

# Avant tout import de l'app : IA simulée, horloge de démo, base de test (SQLite en mémoire, Postgres si fourni)
os.environ["AI_MODE"] = "mock"
os.environ["DEMO_TODAY"] = "2026-11-20"
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "sqlite://")

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.database import get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Base  # noqa: E402
from app.seed import seed_demo  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "samples"
FRONT_DEMO = ROOT.parent / "frontend" / "public" / "demo"
API = "/api/v1"

EMAILS = {
    "alice": "alice.admin@cashlens-demo.test",
    "bruno": "bruno.comptable@cashlens-demo.test",
    "chloe": "chloe.manager@cashlens-demo.test",
    "david": "david.manager@cashlens-demo.test",
    "emma": "emma.collab@cashlens-demo.test",
    "farid": "farid.collab@cashlens-demo.test",
}


@pytest.fixture
def engine():
    url = os.environ["DATABASE_URL"]
    if url.startswith("sqlite"):
        eng = create_engine(url, connect_args={"check_same_thread": False}, poolclass=StaticPool)
    else:
        eng = create_engine(url)
    Base.metadata.drop_all(eng)
    Base.metadata.create_all(eng)
    yield eng
    Base.metadata.drop_all(eng)
    eng.dispose()


@pytest.fixture
def SessionTest(engine):
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@pytest.fixture
def db(SessionTest):
    with SessionTest() as session:
        yield session


@pytest.fixture
def client(SessionTest, db):
    seed_demo(db)

    def _get_db():
        session = SessionTest()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = _get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def settings():
    s = get_settings()
    saved = s.model_dump()
    yield s
    for k, v in saved.items():
        setattr(s, k, v)


class Api:
    """Petit client authentifié : `api.get("/invoices")` → JSON (échoue si le statut n'est pas celui attendu)."""

    def __init__(self, client: TestClient, token: str):
        self.client = client
        self.headers = {"Authorization": f"Bearer {token}"}

    def request(self, method: str, path: str, expected: int = 200, headers: dict | None = None, **kwargs):
        r = self.client.request(method, API + path, headers={**self.headers, **(headers or {})}, **kwargs)
        assert r.status_code == expected, f"{method} {path} → {r.status_code} {r.text}"
        return r.json() if r.content else None

    def get(self, path: str, expected: int = 200, **kw):
        return self.request("GET", path, expected, **kw)

    def post(self, path: str, expected: int = 200, **kw):
        return self.request("POST", path, expected, **kw)

    def put(self, path: str, expected: int = 200, **kw):
        return self.request("PUT", path, expected, **kw)

    def patch(self, path: str, expected: int = 200, **kw):
        return self.request("PATCH", path, expected, **kw)

    def delete(self, path: str, expected: int = 204, **kw):
        return self.request("DELETE", path, expected, **kw)


@pytest.fixture
def login(client):
    def _login(who: str) -> Api:
        r = client.post(f"{API}/auth/login", json={"email": EMAILS[who], "password": "demo"})
        assert r.status_code == 200, r.text
        return Api(client, r.json()["token"])

    return _login


def pdf(name: str) -> bytes:
    return (SAMPLES / "factures" / name).read_bytes()
