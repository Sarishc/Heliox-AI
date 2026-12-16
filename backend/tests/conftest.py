"""Pytest fixtures for database sessions."""

import os
import uuid
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

# Set required env vars before any app modules are imported at collection time.
os.environ.setdefault("SECRET_KEY", "test-secret-key-at-least-32-characters-long-for-pytest")
os.environ.setdefault("ENV", "dev")

from app.models.base import Base

# Ensure all models are registered before create_all (e.g. team_invites)
import app.models  # noqa: F401

# SQLite doesn't know how to compile PostgreSQL ARRAY or JSONB columns.
# Patch the SQLite type compiler so tests that use db_session don't error
# on CREATE TABLE.  This is test-only — production always uses Postgres.
from sqlalchemy.dialects.sqlite.base import SQLiteTypeCompiler  # noqa: E402


def _sqlite_visit_array(self, type_, **kw):
    return "TEXT"


def _sqlite_visit_JSONB(self, type_, **kw):
    return "TEXT"


SQLiteTypeCompiler.visit_ARRAY = _sqlite_visit_array  # type: ignore[attr-defined]
SQLiteTypeCompiler.visit_JSONB = _sqlite_visit_JSONB  # type: ignore[attr-defined]


# Set to a PostgreSQL server URL (any database on it) to run the app tests on a
# throwaway PostgreSQL database instead of in-memory SQLite. CI runs both.
TEST_POSTGRES_SERVER_URL = os.environ.get("HELIOX_TEST_POSTGRES_SERVER_URL")


def _postgres_engine(server_url):
    """Create a fresh database on the server, yield an engine for it, then drop it."""
    from sqlalchemy import text
    from sqlalchemy.engine import make_url

    name = f"heliox_apitest_{uuid.uuid4().hex[:12]}"
    admin = create_engine(server_url, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{name}"'))
        engine = create_engine(make_url(server_url).set(database=name))
        try:
            Base.metadata.create_all(bind=engine)
            yield engine
        finally:
            engine.dispose()
            # WITH (FORCE) needs PostgreSQL 13+
            with admin.connect() as conn:
                conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        admin.dispose()


@pytest.fixture(scope="session")
def db_engine():
    if TEST_POSTGRES_SERVER_URL:
        yield from _postgres_engine(TEST_POSTGRES_SERVER_URL)
        return
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    yield engine


@pytest.fixture
def db_session(db_engine):
    """Provide a test DB session that rolls back all changes after each test.

    Tables are created once per session (in db_engine); each test runs inside a
    SAVEPOINT that is rolled back on teardown.  This avoids the drop_all /
    create_all cycle, which hits SQLite's duplicate-index bug when a column
    has both index=True and an explicit Index() with the same generated name.
    """
    connection = db_engine.connect()
    # Begin a SAVEPOINT so we can rollback without touching the schema.
    transaction = connection.begin_nested()
    session = sessionmaker(autocommit=False, autoflush=False, bind=connection)()
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


# --- API tests on real PostgreSQL -------------------------------------------------------------
# The fixtures above run on SQLite, which accepts things PostgreSQL rejects (unknown enum values,
# naive/aware datetime mixes). API tests that must behave like production use these instead.
# They need HELIOX_MIGRATION_TEST_SERVER_URL (a throwaway server) and a reachable REDIS_URL.


@pytest.fixture(scope="session")
def pg_api_engine():
    from sqlalchemy import text

    from postgres_scratch import SERVER_URL, alembic, scratch_database

    if not SERVER_URL:
        pytest.skip("HELIOX_MIGRATION_TEST_SERVER_URL not set")
    from app.core.db import make_engine

    with scratch_database("heliox_apitest") as url:
        alembic(url, "upgrade", "head")
        # A database whose default zone is not UTC: the app must not depend on the server's zone.
        setup = create_engine(url, isolation_level="AUTOCOMMIT")
        with setup.connect() as conn:
            name = conn.execute(text("SELECT current_database()")).scalar()
            conn.execute(text(f"ALTER DATABASE \"{name}\" SET timezone TO 'America/Los_Angeles'"))
        setup.dispose()
        engine = make_engine(url)
        try:
            yield engine
        finally:
            engine.dispose()


@pytest.fixture
def pg_api(pg_api_engine):
    """Bind the app's own session factory to the scratch database and hand out signed-in clients."""
    import uuid

    from fastapi.testclient import TestClient

    from app.core import db as core_db
    from app.main import app

    previous = core_db.SessionLocal.kw.get("bind")
    core_db.SessionLocal.configure(bind=pg_api_engine)

    class Api:
        password = "Str0ng!Passw0rd#2026"

        def anonymous(self) -> TestClient:
            # Each client gets its own address: login attempts are rate-limited per client, and a
            # shared one would make these tests fail when the suite is run twice within a minute.
            peer = f"10.{uuid.uuid4().int % 250}.{uuid.uuid4().int % 250}.{uuid.uuid4().int % 250 + 1}"
            return TestClient(app, raise_server_exceptions=False, client=(peer, 50000))

        def signed_in(self, label: str = "user") -> TestClient:
            """Register and log in a new user; the client carries the session cookie."""
            client = self.anonymous()
            email = f"{label}-{uuid.uuid4().hex[:10]}@acme-ml.dev"
            created = client.post(
                "/api/v1/auth/register", json={"email": email, "password": self.password, "full_name": label.title()}
            )
            assert created.status_code == 201, created.text
            logged_in = client.post("/api/v1/auth/login", data={"username": email, "password": self.password})
            assert logged_in.status_code == 200, logged_in.text
            client.email = email
            client.team_id = client.get("/api/v1/me").json()["team_id"]
            return client

        def session(self):
            return core_db.SessionLocal()

    try:
        yield Api()
    finally:
        core_db.SessionLocal.configure(bind=previous)
