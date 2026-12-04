"""DB fixtures: every DB test runs on in-memory SQLite and on a real PostgreSQL.

The Postgres variant creates a throwaway database, builds its schema by running the real
Alembic migrations (so the migration is tested too), and drops it afterwards. It is skipped
when no Postgres is reachable via DATABASE_URL.
"""
from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import Base

BACKEND = Path(__file__).resolve().parents[1]


def _postgres_engine(monkeypatch):
    url = get_settings().database_url
    if not url.startswith("postgresql"):
        pytest.skip("DATABASE_URL not configured for PostgreSQL")
    admin = create_engine(make_url(url).set(database="postgres"), isolation_level="AUTOCOMMIT")
    name = f"uniguide_test_{uuid.uuid4().hex[:8]}"
    try:
        with admin.connect() as c:
            c.execute(text(f'CREATE DATABASE "{name}"'))
    except Exception as exc:
        admin.dispose()
        pytest.skip(f"PostgreSQL not reachable: {type(exc).__name__}")
    test_url = make_url(url).set(database=name).render_as_string(hide_password=False)

    monkeypatch.setenv("DATABASE_URL", test_url)
    get_settings.cache_clear()
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    command.upgrade(cfg, "head")

    engine = create_engine(test_url)
    yield engine
    engine.dispose()
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
    admin.dispose()
    get_settings.cache_clear()


@pytest.fixture(params=["sqlite", "postgres"])
def db(request, monkeypatch):
    if request.param == "sqlite":
        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine)
        with Session(engine) as s:
            yield s
        engine.dispose()
    else:
        gen = _postgres_engine(monkeypatch)
        engine = next(gen)
        with Session(engine) as s:
            yield s
        gen.close()
