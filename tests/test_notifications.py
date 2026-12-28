"""Tests TDD para alertas diarias (Telegram / escritorio) y control de duplicados `notified_at`."""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace
from unittest.mock import MagicMock

from sqlalchemy import text

from jobradar.notifications import format_digest_message
from jobradar.db import get_engine, get_session_factory, init_db
from jobradar.models import Job
from jobradar.notifications import select_top_alert_jobs, send_daily_digest


def test_select_top_alert_jobs_filters_verdict_threshold_and_notified(tmp_path) -> None:
    from datetime import datetime, UTC

    db_url = f"sqlite:///{tmp_path / 'alerts_select.db'}"
    init_db(db_url)
    factory = get_session_factory(db_url)

    with factory() as db:
        db.add_all(
            [
                Job(
                    source="remotive",
                    dedup_key="a|1|r",
                    title="Top AI 1",
                    company="Alpha",
                    scoring_status="scored",
                    verdict="aplicar",
                    score_total=92.0,
                    kanban_status="nueva",
                ),
                Job(
                    source="remotive",
                    dedup_key="a|2|r",
                    title="Top AI 2",
                    company="Beta",
                    scoring_status="scored",
                    verdict="aplicar",
                    score_total=84.0,
                    kanban_status="interesante",
                ),
                Job(
                    source="remotive",
                    dedup_key="a|3|r",
                    title="Top AI 3",
                    company="Gamma",
                    scoring_status="scored",
                    verdict="aplicar",
                    score_total=78.0,
                    kanban_status="nueva",
                ),
                Job(
                    source="remotive",
                    dedup_key="a|4|r",
                    title="Top AI 4 (below limit 3)",
                    company="Delta",
                    scoring_status="scored",
                    verdict="aplicar",
                    score_total=76.0,
                    kanban_status="nueva",
                ),
                Job(
                    source="remotive",
                    dedup_key="a|5|r",
                    title="Below threshold",
                    company="LowCo",
                    scoring_status="scored",
                    verdict="aplicar",
                    score_total=72.0,
                    kanban_status="nueva",
                ),
                Job(
                    source="remotive",
                    dedup_key="a|6|r",
                    title="Already notified",
                    company="OldCo",
                    scoring_status="scored",
                    verdict="aplicar",
                    score_total=95.0,
                    kanban_status="nueva",
                    notified_at=datetime.now(UTC),
                ),
                Job(
                    source="remotive",
                    dedup_key="a|7|r",
                    title="Discarded",
                    company="NoCo",
                    scoring_status="scored",
                    verdict="aplicar",
                    score_total=90.0,
                    kanban_status="descartada",
                ),
                Job(
                    source="remotive",
                    dedup_key="a|8|r",
                    title="Guardar verdict",
                    company="WaitCo",
                    scoring_status="scored",
                    verdict="guardar",
                    score_total=88.0,
                    kanban_status="nueva",
                ),
                Job(
                    source="fixture:demo",
                    dedup_key="a|9|r",
                    title="Oferta de ejemplo",
                    company="DemoCo",
                    scoring_status="scored",
                    verdict="aplicar",
                    score_total=99.0,
                    kanban_status="nueva",
                ),
            ]
        )
        db.commit()

        top = select_top_alert_jobs(db, min_score=75.0, limit=3)
        assert [j.company for j in top] == ["Alpha", "Beta", "Gamma"]

    get_engine(db_url).dispose()


def test_send_daily_digest_sends_telegram_and_marks_notified_once(tmp_path, monkeypatch) -> None:
    db_url = f"sqlite:///{tmp_path / 'alerts_send.db'}"
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:FAKE_TOKEN")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "987654321")
    monkeypatch.setenv("DESKTOP_NOTIFICATIONS_ENABLED", "true")

    init_db(db_url)
    factory = get_session_factory(db_url)

    sent_payloads: list[dict] = []
    fake_resp = MagicMock()
    fake_resp.raise_for_status.return_value = None

    def _fake_post(url, json=None, timeout=None):
        sent_payloads.append({"url": url, "json": json})
        return fake_resp

    desktop_calls: list[list[str]] = []

    def _fake_run(cmd, **_kw):
        desktop_calls.append(cmd)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr("jobradar.notifications.httpx.post", _fake_post)
    monkeypatch.setattr("jobradar.notifications.subprocess.run", _fake_run)
    monkeypatch.setattr("jobradar.notifications.sys.platform", "darwin")

    with factory() as db:
        db.add(
            Job(
                source="ashby:demo",
                dedup_key="alpha|ai|remote",
                title="Applied AI Engineer",
                company="AlphaAI",
                location="Remote EU",
                canonical_url="https://jobs.example.com/alpha",
                salary_min=45000,
                salary_max=55000,
                salary_currency="EUR",
                scoring_status="scored",
                verdict="aplicar",
                score_total=88.5,
                kanban_status="nueva",
            )
        )
        db.commit()

        first = send_daily_digest(db)
        assert first["count"] == 1
        assert first["telegram_sent"] is True
        assert first["desktop_sent"] is True
        assert len(sent_payloads) == 1
        assert "AlphaAI" in sent_payloads[0]["json"]["text"]
        assert "88.5" in sent_payloads[0]["json"]["text"] or "89" in sent_payloads[0]["json"]["text"]
        assert len(desktop_calls) == 1

        # Segunda ejecución inmediata: ya está marcada como notificada -> 0 envíos
        second = send_daily_digest(db)
        assert second["count"] == 0
        assert len(sent_payloads) == 1

    get_engine(db_url).dispose()


def test_sqlite_migration_adds_notified_at_column(tmp_path) -> None:
    db_path = tmp_path / "legacy_notified.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE jobs (id INTEGER PRIMARY KEY, source VARCHAR(80), dedup_key VARCHAR(300) UNIQUE, "
        "title VARCHAR(250), company VARCHAR(180), location VARCHAR(180), remote_type VARCHAR(30), "
        "description TEXT, salary_currency VARCHAR(10), salary_is_estimated BOOLEAN, fetched_at DATETIME, "
        "kanban_status VARCHAR(30), notes TEXT, scoring_status VARCHAR(30))"
    )
    conn.commit()
    conn.close()

    db_url = f"sqlite:///{db_path}"
    init_db(db_url)
    engine = get_engine(db_url)
    with engine.connect() as c:
        cols = {row[1] for row in c.execute(text("PRAGMA table_info(jobs)")).fetchall()}
    assert "notified_at" in cols
    engine.dispose()


def test_digest_credits_adzuna() -> None:
    job = Job(id=1, source="adzuna", title="Administrativo", company="Acme", location="Madrid", score_total=80.0)
    assert "Adzuna: https://www.adzuna.es" in format_digest_message([job])
    job.source = "remotive"
    assert "Adzuna" not in format_digest_message([job])
