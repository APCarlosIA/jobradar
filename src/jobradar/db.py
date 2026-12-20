"""Gestión de engine y sesiones SQLAlchemy para SQLite."""

from collections.abc import Generator
import logging
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from jobradar.config import get_settings

logger = logging.getLogger(__name__)

# Columnas opcionales añadidas a `jobs` que pueden faltar en DBs SQLite antiguas
_JOBS_MIGRATION_COLUMNS: tuple[tuple[str, str], ...] = (
    ("posted_at", "DATETIME"),
    ("prefilter_reason", "VARCHAR(250)"),
    ("score_hash", "VARCHAR(64)"),
)


class Base(DeclarativeBase):
    """Clase base para modelos ORM."""


_engine = None
_SessionLocal = None


def get_engine(database_url: str | None = None):
    """Crea o devuelve el engine SQLAlchemy."""
    global _engine, _SessionLocal
    url = database_url or get_settings().database_url
    if _engine is None or (database_url is not None and str(_engine.url) != database_url):
        if _engine is not None:
            _engine.dispose()
        is_sqlite = url.startswith("sqlite")
        connect_args = {"check_same_thread": False} if is_sqlite else {}
        _engine = create_engine(url, connect_args=connect_args, future=True)
        if is_sqlite:
            @event.listens_for(_engine, "connect")
            def _configure_sqlite(dbapi_connection, _connection_record) -> None:
                cursor = dbapi_connection.cursor()
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.execute("PRAGMA busy_timeout=5000")
                cursor.close()
        _SessionLocal = sessionmaker(bind=_engine, autoflush=False, autocommit=False, expire_on_commit=False)
    return _engine


def get_session_factory(database_url: str | None = None) -> sessionmaker[Session]:
    """Devuelve la factoría de sesiones ligada al engine activo."""
    get_engine(database_url)
    assert _SessionLocal is not None
    return _SessionLocal


def ensure_schema_migrations(engine) -> None:
    """Aplica migraciones aditivas ligeras e idempotentes en SQLite sin perder datos."""
    if not str(engine.url).startswith("sqlite"):
        return
    with engine.begin() as conn:
        existing_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(jobs)")).fetchall()}
        if not existing_cols:
            return
        for col_name, col_type in _JOBS_MIGRATION_COLUMNS:
            if col_name not in existing_cols:
                logger.info("Aplicando migración SQLite: añadiendo columna jobs.%s (%s)", col_name, col_type)
                conn.execute(text(f"ALTER TABLE jobs ADD COLUMN {col_name} {col_type}"))


def init_db(database_url: str | None = None) -> None:
    """Crea todas las tablas definidas en Base.metadata y aplica migraciones aditivas."""
    from jobradar import models  # noqa: F401

    engine = get_engine(database_url)
    Base.metadata.create_all(bind=engine)
    ensure_schema_migrations(engine)


def get_db() -> Generator[Session, None, None]:
    """Dependencia FastAPI para obtener una sesión de base de datos."""
    factory = get_session_factory()
    db = factory()
    try:
        yield db
    finally:
        db.close()
