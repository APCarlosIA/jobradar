"""Gestión de engine y sesiones SQLAlchemy para SQLite."""

from collections.abc import Generator
from datetime import datetime, timedelta, UTC
import logging
from sqlalchemy import create_engine, event, text, update
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from jobradar.config import ensure_data_dir, get_settings

logger = logging.getLogger(__name__)

# Columnas opcionales añadidas que pueden faltar en DBs SQLite antiguas
_JOBS_MIGRATION_COLUMNS: tuple[tuple[str, str], ...] = (
    ("posted_at", "DATETIME"),
    ("prefilter_reason", "VARCHAR(250)"),
    ("score_hash", "VARCHAR(64)"),
    ("notified_at", "DATETIME"),
    ("score_attempts", "INTEGER DEFAULT 0"),
    ("role_summary", "TEXT"),
)
_LLM_USAGE_MIGRATION_COLUMNS: tuple[tuple[str, str], ...] = (
    ("input_tokens", "INTEGER DEFAULT 0"),
    ("output_tokens", "INTEGER DEFAULT 0"),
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
        for table_name, migrations in (
            ("jobs", _JOBS_MIGRATION_COLUMNS),
            ("llm_usage", _LLM_USAGE_MIGRATION_COLUMNS),
        ):
            existing_cols = {
                row[1] for row in conn.execute(text(f"PRAGMA table_info({table_name})")).fetchall()
            }
            if not existing_cols:
                continue
            for col_name, col_type in migrations:
                if col_name not in existing_cols:
                    logger.info(
                        "Aplicando migración SQLite: añadiendo columna %s.%s (%s)",
                        table_name,
                        col_name,
                        col_type,
                    )
                    conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_type}"))
        jobs_cols = {
            row[1] for row in conn.execute(text("PRAGMA table_info(jobs)")).fetchall()
        }
        for idx_name, col_name in (
            ("ix_jobs_posted_at", "posted_at"),
            ("ix_jobs_fetched_at", "fetched_at"),
            ("ix_jobs_verdict", "verdict"),
            ("ix_jobs_notified_at", "notified_at"),
        ):
            if col_name in jobs_cols:
                conn.execute(text(f"CREATE INDEX IF NOT EXISTS {idx_name} ON jobs ({col_name})"))


def ensure_fts5_index(engine) -> None:
    """Crea el índice SQLite FTS5 (`jobs_fts`) y sus triggers de sincronización si no existen."""
    if not str(engine.url).startswith("sqlite"):
        return
    with engine.begin() as conn:
        existed = (
            conn.execute(
                text("SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobs_fts'")
            ).scalar()
            is not None
        )
        conn.execute(
            text(
                "CREATE VIRTUAL TABLE IF NOT EXISTS jobs_fts USING fts5("
                "title, company, description, content='jobs', content_rowid='id')"
            )
        )
        conn.execute(
            text(
                "CREATE TRIGGER IF NOT EXISTS jobs_ai AFTER INSERT ON jobs BEGIN "
                "INSERT INTO jobs_fts(rowid, title, company, description) "
                "VALUES (new.id, new.title, new.company, new.description); END"
            )
        )
        conn.execute(
            text(
                "CREATE TRIGGER IF NOT EXISTS jobs_ad AFTER DELETE ON jobs BEGIN "
                "INSERT INTO jobs_fts(jobs_fts, rowid, title, company, description) "
                "VALUES ('delete', old.id, old.title, old.company, old.description); END"
            )
        )
        conn.execute(
            text(
                "CREATE TRIGGER IF NOT EXISTS jobs_au AFTER UPDATE ON jobs BEGIN "
                "INSERT INTO jobs_fts(jobs_fts, rowid, title, company, description) "
                "VALUES ('delete', old.id, old.title, old.company, old.description); "
                "INSERT INTO jobs_fts(rowid, title, company, description) "
                "VALUES (new.id, new.title, new.company, new.description); END"
            )
        )
        if not existed:
            conn.execute(text("INSERT INTO jobs_fts(jobs_fts) VALUES('rebuild')"))


def init_db(database_url: str | None = None) -> None:
    """Crea todas las tablas definidas en Base.metadata, aplica migraciones y asegura FTS5."""
    ensure_data_dir()
    from jobradar import models  # noqa: F401

    engine = get_engine(database_url)
    Base.metadata.create_all(bind=engine)
    ensure_schema_migrations(engine)
    ensure_fts5_index(engine)


def get_db() -> Generator[Session, None, None]:
    """Dependencia FastAPI para obtener una sesión de base de datos."""
    factory = get_session_factory()
    db = factory()
    try:
        yield db
    finally:
        db.close()


def prune_filtered_descriptions(db: Session, older_than_days: int = 14) -> int:
    """Vacía `description` en ofertas `filtered_out` antiguas conservando `dedup_key` y `canonical_url`."""
    from jobradar.models import Job

    cutoff = (datetime.now(UTC) - timedelta(days=max(0, older_than_days))).replace(tzinfo=None)
    protected_kanban = ("interesante", "aplicada", "entrevista")
    stmt = (
        update(Job)
        .where(
            Job.scoring_status == "filtered_out",
            Job.kanban_status.notin_(protected_kanban),
            Job.description != "",
            Job.fetched_at <= cutoff,
        )
        .values(description="")
    )
    result = db.execute(stmt)
    db.commit()
    return int(result.rowcount or 0)


def vacuum_sqlite(engine) -> None:
    """Ejecuta `VACUUM` en SQLite para recuperar espacio en disco tras purgar descripciones."""
    if not str(engine.url).startswith("sqlite"):
        return
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text("VACUUM"))
