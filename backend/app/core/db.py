"""Database connection and session management with SQLAlchemy 2.0."""

import logging
import time
from typing import Generator

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import QueuePool

from app.core.config import get_settings

# Import Base from models to ensure all models are registered
from app.models.base import Base  # noqa: F401

settings = get_settings()
logger = logging.getLogger(__name__)
SLOW_SQL_THRESHOLD_MS = 200
POOL_SIZE = 20
MAX_OVERFLOW = 30


def make_engine(url: str):
    """Create an engine with the application's pool settings (optimized for 100 concurrent users).

    pool_size=20 + max_overflow=30 = 50 max connections per worker.
    """
    options = {}
    if url.startswith("postgresql"):
        # Timestamps are written as naive UTC and read back as UTC. Pin the session zone so that
        # holds whatever the server's or database's default zone is: without it an aware value
        # sent to a `timestamp` column is shifted into the server's local time.
        options["connect_args"] = {"options": "-c timezone=utc"}
    return create_engine(
        url,
        poolclass=QueuePool,
        **options,
        pool_size=POOL_SIZE,
        max_overflow=MAX_OVERFLOW,
        pool_pre_ping=True,  # Verify connections before using them
        pool_recycle=3600,  # Recycle connections after 1 hour
        echo=settings.LOG_LEVEL == "DEBUG",  # Log SQL queries in debug mode
    )


def make_async_engine(url: str):
    """Async (asyncpg) engine for the job ingestion service, with the same UTC session zone."""
    from sqlalchemy.ext.asyncio import create_async_engine

    async_url = url.replace("postgresql+psycopg2://", "postgresql+asyncpg://")
    return create_async_engine(async_url, echo=False, connect_args={"server_settings": {"timezone": "UTC"}})


engine = make_engine(settings.DATABASE_URL)


# Slow query profiling: log SQL exceeding 200ms
@event.listens_for(engine, "before_cursor_execute")
def _before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
    conn.info.setdefault("query_start_time", []).append(time.perf_counter())


@event.listens_for(engine, "after_cursor_execute")
def _after_cursor_execute(conn, cursor, statement, parameters, context, executemany):
    if conn.info.get("query_start_time"):
        elapsed_ms = (time.perf_counter() - conn.info["query_start_time"].pop()) * 1000
        if elapsed_ms > SLOW_SQL_THRESHOLD_MS:
            stmt_preview = (statement[:200] + "…") if len(statement) > 200 else statement
            logger.warning(
                f"SLOW SQL ({elapsed_ms:.0f}ms): {stmt_preview}",
                extra={"duration_ms": round(elapsed_ms), "sql_preview": stmt_preview},
            )


# Session factory
SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
    class_=Session,
    expire_on_commit=False,
)


def get_db() -> Generator[Session, None, None]:
    """
    FastAPI dependency that provides a database session.

    Yields:
        Session: SQLAlchemy database session

    Example:
        @app.get("/items/")
        def read_items(db: Session = Depends(get_db)):
            return db.query(Item).all()
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def check_db_connection() -> bool:
    """
    Check if database connection is healthy.

    Returns:
        bool: True if connection is healthy, False otherwise

    This performs a simple SELECT 1 query to verify the connection.
    Safe to use in health check endpoints.
    """
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return True
    except Exception as e:
        # Log database connection failure with warning level
        logger.warning(
            f"Database connection check failed: {type(e).__name__}",
            exc_info=True,
            extra={"error_type": type(e).__name__},
        )
        return False


# Records when each team first reaches an activation step (HLX-078). Imported here so that every
# process that saves data, the API and the workers alike, has the hooks.
import app.services.activation  # noqa: E402,F401
