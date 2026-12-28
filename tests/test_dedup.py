"""Tests TDD para deduplicación e idempotencia de ingesta."""

from __future__ import annotations

from sqlalchemy import select

from jobradar.db import get_engine, get_session_factory, init_db
from jobradar.ingestion.dedup import build_dedup_key, canonicalize_url, ingest_jobs
from jobradar.models import Job
from jobradar.sources.base import RawJob
from datetime import UTC


def test_canonicalize_url_strips_tracking_params() -> None:
    u1 = "https://www.linkedin.com/comm/jobs/view/4123456789/?trackingId=abc&utm_source=email"
    u2 = "https://www.linkedin.com/comm/jobs/view/4123456789/"
    assert canonicalize_url(u1) == canonicalize_url(u2)
    assert "trackingId" not in (canonicalize_url(u1) or "")
    assert "utm_source" not in (canonicalize_url(u1) or "")


def test_dedup_key_normalizes_company_title_location() -> None:
    k1 = build_dedup_key("Bending Spoons S.p.A.", "  Applied AI Engineer  ", "Remote (EU)")
    k2 = build_dedup_key("bending spoons spa", "applied ai engineer", "remote eu")
    assert k1 == k2


def test_ingest_jobs_is_idempotent_on_url_and_dedup_key(tmp_path) -> None:
    db_url = f"sqlite:///{tmp_path / 'dedup.db'}"
    init_db(db_url)
    factory = get_session_factory(db_url)

    jobs = [
        RawJob(
            source="remoteok",
            title="AI Engineer",
            company="Acme AI",
            location="Remote EU",
            remote_type="remote",
            url="https://example.com/jobs/1?utm_medium=rss",
            description="Python & MCP",
        ),
        # Misma URL sin UTM -> duplicada
        RawJob(
            source="himalayas",
            title="AI Engineer (Senior)",
            company="Acme AI",
            location="Remote EU",
            remote_type="remote",
            url="https://example.com/jobs/1",
            description="Python & MCP",
        ),
        # Distinta URL pero mismo (empresa, título, ubicación) -> duplicada
        RawJob(
            source="lever:acme",
            title="AI Engineer",
            company="Acme AI",
            location="Remote EU",
            remote_type="remote",
            url="https://jobs.lever.co/acme/999",
            description="Python & MCP",
        ),
    ]

    with factory() as db:
        ins1, dup1 = ingest_jobs(db, jobs)
        ins2, dup2 = ingest_jobs(db, jobs)

    assert ins1 == 1
    assert dup1 == 2
    assert ins2 == 0
    assert dup2 == 3
    get_engine(db_url).dispose()


def test_canonicalize_url_keeps_greenhouse_job_id() -> None:
    u1 = "https://acme.com/careers?gh_jid=11111&utm_source=linkedin"
    u2 = "https://acme.com/careers?gh_jid=22222&utm_source=linkedin"
    c1 = canonicalize_url(u1)
    c2 = canonicalize_url(u2)
    assert c1 != c2
    assert "gh_jid=11111" in (c1 or "")
    assert "gh_jid=22222" in (c2 or "")
    assert "utm_source" not in (c1 or "")


def test_run_ingestion_rolls_back_and_isolates_db_errors(tmp_path) -> None:
    from jobradar.ingestion.pipeline import run_ingestion
    from jobradar.sources.base import JobSource

    class BrokenDbSource(JobSource):
        name = "broken_db"

        def fetch(self) -> list[RawJob]:
            # Dos jobs con misma canonical_url en la misma fuente -> dedup lo maneja,
            # así que simulamos un error directo en fetch/commit
            raise RuntimeError("Fallo simulado de fuente")

    class HealthySource(JobSource):
        name = "healthy"

        def fetch(self) -> list[RawJob]:
            return [
                RawJob(
                    source="healthy",
                    title="AI Engineer",
                    company="GoodCo",
                    location="Remote (EU)",
                    remote_type="remote",
                    url="https://goodco.example/jobs/1",
                    description="Python & LLM",
                )
            ]

    db_url = f"sqlite:///{tmp_path / 'pipeline.db'}"
    init_db(db_url)
    factory = get_session_factory(db_url)

    with factory() as db:
        runs = run_ingestion(db, sources=[BrokenDbSource(), HealthySource()])

    assert len(runs) == 2
    by_source = {run.source_name: run for run in runs}  # las fuentes terminan en cualquier orden
    assert by_source["broken_db"].status == "error"
    assert by_source["healthy"].status == "ok"
    assert by_source["healthy"].inserted_count == 1
    get_engine(db_url).dispose()


def test_ingest_jobs_backfills_posted_at_on_duplicate(tmp_path) -> None:
    from datetime import datetime
    from sqlalchemy import select
    from jobradar.models import Job

    db_url = f"sqlite:///{tmp_path / 'backfill.db'}"
    init_db(db_url)
    factory = get_session_factory(db_url)

    job_without_date = RawJob(
        source="remoteok",
        title="AI Engineer",
        company="BackfillCo",
        location="Remote (EU)",
        remote_type="remote",
        url="https://backfill.example/jobs/1",
        description="Python & Agents",
        posted_at=None,
    )
    published = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
    job_with_date = job_without_date.model_copy(update={"posted_at": published})

    with factory() as db:
        ins1, dup1 = ingest_jobs(db, [job_without_date])
        ins2, dup2 = ingest_jobs(db, [job_with_date])
        stored = db.scalar(select(Job).where(Job.company == "BackfillCo"))

    assert (ins1, dup1) == (1, 0)
    assert (ins2, dup2) == (0, 1)
    assert stored is not None
    assert stored.posted_at is not None
    assert stored.posted_at.year == 2026 and stored.posted_at.month == 12 and stored.posted_at.day == 10
    get_engine(db_url).dispose()


def test_parse_datetime_supports_common_source_formats() -> None:
    from jobradar.sources.base import parse_datetime

    assert parse_datetime("2026-12-01T10:30:00Z") is not None
    assert parse_datetime(1764585000) is not None
    assert parse_datetime(1764585000000) is not None  # milisegundos (Lever)
    assert parse_datetime("Tue, 01 Dec 2026 10:30:00 +0000") is not None  # RFC 2822 (RSS / email)
    assert parse_datetime(None) is None
    assert parse_datetime("not-a-date") is None


def test_run_ingestion_purges_sample_fixtures_when_real_jobs_arrive(tmp_path) -> None:
    from sqlalchemy import select
    from jobradar.fixtures_loader import load_sample_fixtures_if_empty
    from jobradar.ingestion.pipeline import run_ingestion
    from jobradar.models import Job
    from jobradar.sources.base import JobSource

    class EmptySource(JobSource):
        name = "empty"

        def fetch(self) -> list[RawJob]:
            return []

    class RealSource(JobSource):
        name = "real"

        def fetch(self) -> list[RawJob]:
            return [
                RawJob(
                    source="remoteok",
                    title="Applied AI Engineer",
                    company="RealCo",
                    location="Remote (EU)",
                    remote_type="remote",
                    url="https://remoteok.com/remote-jobs/realco-ai",
                    description="Python & LLMs",
                )
            ]

    db_url = f"sqlite:///{tmp_path / 'purge_fixtures.db'}"
    init_db(db_url)
    factory = get_session_factory(db_url)

    with factory() as db:
        assert load_sample_fixtures_if_empty(db) == 5

        # Si ninguna fuente devuelve ofertas, los fixtures se conservan
        run_ingestion(db, sources=[EmptySource()])
        assert len(db.scalars(select(Job)).all()) == 5

        # Al llegar ofertas reales, los fixtures se eliminan automáticamente
        run_ingestion(db, sources=[RealSource()])
        remaining = db.scalars(select(Job)).all()
        assert len(remaining) == 1
        assert remaining[0].company == "RealCo"
        assert not remaining[0].source.startswith("fixture:")

    get_engine(db_url).dispose()


def test_canonicalize_url_rejects_non_http_schemes_and_strips_extra_tracking() -> None:
    assert canonicalize_url("javascript:alert(1)") is None
    assert canonicalize_url("data:text/html,<script>alert(1)</script>") is None
    assert canonicalize_url("file:///etc/passwd") is None
    u = canonicalize_url("https://jobs.example.com/ai?fbclid=123&gclid=456&gh_src=abc&id=7")
    assert u == "https://jobs.example.com/ai?id=7"


def test_build_dedup_key_normalizes_remote_location_variants() -> None:
    k1 = build_dedup_key("Acme AI", "Applied AI Engineer", "Remote")
    k2 = build_dedup_key("Acme AI", "Applied AI Engineer", "Remote - Spain")
    k3 = build_dedup_key("Acme AI", "Applied AI Engineer", "Remote (EU)")
    assert k1 == k2 == k3


def test_run_ingestion_isolates_failing_source_and_records_partial_errors(tmp_path) -> None:
    from jobradar.ingestion.pipeline import run_ingestion
    from jobradar.sources.base import JobSource

    class FailingSource(JobSource):
        name = "broken_src"

        def fetch(self) -> list[RawJob]:
            raise RuntimeError("API 503")

    class PartialSource(JobSource):
        name = "partial_ats"

        def __init__(self) -> None:
            self.last_errors = ["greenhouse:badslug (HTTPStatusError)"]
            self.on_ingested_called = False

        def fetch(self) -> list[RawJob]:
            return [
                RawJob(
                    source="greenhouse:good",
                    title="AI Engineer",
                    company="GoodCo",
                    location="Remote (EU)",
                    remote_type="remote",
                    url="https://jobs.example.com/good-1",
                    description="Python & MCP",
                )
            ]

        def on_ingested(self) -> None:
            self.on_ingested_called = True

    db_url = f"sqlite:///{tmp_path / 'isolation.db'}"
    init_db(db_url)
    factory = get_session_factory(db_url)
    partial = PartialSource()

    with factory() as db:
        runs = run_ingestion(db, sources=[FailingSource(), partial])
        assert len(runs) == 2
        assert runs[0].status == "error"
        assert "RuntimeError: API 503" in (runs[0].error_message or "")
        assert runs[1].status == "ok"
        assert runs[1].inserted_count == 1
        assert "greenhouse:badslug" in (runs[1].error_message or "")
        assert partial.on_ingested_called is True

    get_engine(db_url).dispose()


def test_ingest_jobs_avoids_n_plus_1_queries_on_large_batch(tmp_path) -> None:
    from sqlalchemy import event

    db_url = f"sqlite:///{tmp_path / 'batch_dedup.db'}"
    init_db(db_url)
    engine = get_engine(db_url)
    factory = get_session_factory(db_url)

    # Semilla previa de 20 ofertas
    seed = [
        RawJob(
            source="remotive",
            title=f"AI Engineer {i}",
            company=f"SeedCo {i}",
            location="Remote",
            url=f"https://example.com/job/{i}",
            description="Python LLM",
        )
        for i in range(20)
    ]
    with factory() as db:
        ingest_jobs(db, seed)

    # Lote de 200 ofertas: 20 duplicadas en DB + 10 duplicadas intra-lote + 170 nuevas
    batch = [
        RawJob(
            source="remotive",
            title=f"AI Engineer {i}",
            company=f"SeedCo {i}" if i < 20 else f"NewCo {i}",
            location="Remote",
            url=f"https://example.com/job/{i}",
            description="Python LLM",
        )
        for i in range(190)
    ] + [
        RawJob(
            source="remotive",
            title=f"AI Engineer {i}",
            company=f"NewCo {i}",
            location="Remote",
            url=f"https://example.com/job/{i}",
            description="Python LLM",
        )
        for i in range(20, 30)
    ]

    select_count = 0

    def _count_selects(_conn, _cursor, statement, _params, _ctx, _execmany) -> None:
        nonlocal select_count
        if statement.lstrip().upper().startswith("SELECT"):
            select_count += 1

    event.listen(engine, "before_cursor_execute", _count_selects)
    try:
        with factory() as db:
            inserted, duplicates = ingest_jobs(db, batch)
    finally:
        event.remove(engine, "before_cursor_execute", _count_selects)

    assert inserted == 170
    assert duplicates == 30
    # Con precarga por lotes debe hacer <= 5 SELECTs (antes hacía ~400)
    assert select_count <= 5
    engine.dispose()


def test_own_dedup_key_keeps_offers_without_company(tmp_path) -> None:
    db_url = f"sqlite:///{tmp_path / 'regional.db'}"
    init_db(db_url)
    same = {"source": "ecyl", "title": "Camarero", "company": "No indicada", "location": "León, León, España"}
    with get_session_factory(db_url)() as db:
        inserted, _ = ingest_jobs(db, [RawJob(**same, dedup_key="ecyl|1"), RawJob(**same, dedup_key="ecyl|2")])
    assert inserted == 2
    get_engine(db_url).dispose()


def _adzuna(external_id: str, *, predicted: bool = False, **extra) -> RawJob:
    base = {"source": "adzuna", "title": "Administrativo", "company": "Acme", "location": "Madrid"}
    return RawJob(**(base | extra), external_id=external_id, salary_predicted=predicted)


def test_estimated_adzuna_salary_is_withdrawn_from_stored_offers(tmp_path) -> None:
    db_url = f"sqlite:///{tmp_path / 's.db'}"
    init_db(db_url)
    paid = {"salary_min": 20000, "salary_max": 25000}
    with get_session_factory(db_url)() as db:
        ingest_jobs(db, [
            _adzuna("1", **paid),
            _adzuna("2", title="Contable", **paid),
            _adzuna("3", title="Recepcionista", **paid),
            _adzuna("9", title="Auxiliar", source="jooble", **paid),
            _adzuna("5", title="Cajero", **paid),
        ])
        for job in db.scalars(select(Job)):
            job.scoring_status, job.score_total, job.score_hash = "scored", 60.0, "h"
        db.scalar(select(Job).where(Job.title == "Cajero")).scoring_status = "filtered_out"
        db.commit()

        ingest_jobs(db, [
            _adzuna("1", predicted=True, title="Administrativo/a"),  # reaparece con otro título
            _adzuna("2", title="Contable"),  # sin importes, pero sin marca de estimado
            _adzuna("4", predicted=True, title="Recepcionista"),  # otro anuncio con la misma dedup_key
            _adzuna("9", predicted=True, title="Auxiliar"),
            _adzuna("5", predicted=True, title="Cajero"),
        ])
        rows = {(j.title, j.external_id): (j.salary_min, j.salary_max, j.scoring_status, j.score_hash)
                for j in db.scalars(select(Job)) if j.title != "Administrativo/a"}
    assert rows == {
        ("Administrativo", "1"): (None, None, "pending_score", "obsoleta"),
        ("Contable", "2"): (20000, 25000, "scored", "h"),
        ("Recepcionista", "3"): (20000, 25000, "scored", "h"),
        ("Auxiliar", "9"): (20000, 25000, "scored", "h"),
        ("Cajero", "5"): (None, None, "filtered_out", "obsoleta"),
    }


def test_estimate_made_by_the_ai_survives_the_next_search(tmp_path) -> None:
    db_url = f"sqlite:///{tmp_path / 'ai.db'}"
    init_db(db_url)
    with get_session_factory(db_url)() as db:
        ingest_jobs(db, [_adzuna("1", predicted=True)])
        job = db.scalar(select(Job))
        job.salary_min, job.salary_max, job.salary_is_estimated, job.scoring_status = 18000, 21000, True, "scored"
        db.commit()
        ingest_jobs(db, [_adzuna("1", predicted=True)])
        job = db.scalar(select(Job))
        assert (job.salary_min, job.salary_max, job.scoring_status) == (18000, 21000, "scored")
