import os

# Avant tout import de l'app : IA simulée, base de test (SQLite en mémoire par défaut, Postgres si fourni)
os.environ["AI_MODE"] = "mock"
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

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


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
def client(SessionTest):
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
def demo(db):
    return seed_demo(db)


@pytest.fixture
def alice(demo):
    return {"X-User-Id": str(demo["users"]["Alice Martin"])}


@pytest.fixture
def settings():
    s = get_settings()
    saved = s.model_dump()
    yield s
    for k, v in saved.items():
        setattr(s, k, v)


def pdf(name: str) -> bytes:
    return (SAMPLES / "factures" / name).read_bytes()


def upload(client, headers, entity_id, name, extra_headers=None):
    return client.post(
        "/api/invoices/upload",
        headers={**headers, **(extra_headers or {})},
        data={"entity_id": str(entity_id)},
        files={"file": (name, pdf(name), "application/pdf")},
    )
