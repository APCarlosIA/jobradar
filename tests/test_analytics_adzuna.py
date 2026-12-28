from datetime import UTC, datetime

from jobradar.analytics import build_market_report, render_market_markdown
from jobradar.db import get_session_factory, init_db
from jobradar.models import Job
from jobradar.notifications import send_daily_digest


def _add(db, source: str, key: str) -> None:
    db.add(Job(source=source, external_id=key, dedup_key=key, title="Administrativo", company="Gestoría",
               location="Madrid", remote_type="onsite", scoring_status="scored", score_total=90.0,
               verdict="aplicar", posted_at=datetime.now(UTC), fetched_at=datetime.now(UTC)))


def test_adzuna_warning_survives_a_long_source_list() -> None:
    init_db()
    with get_session_factory()() as db:
        db.query(Job).delete()
        for n in range(20):
            for i in range(2):
                _add(db, f"greenhouse:{n}", f"g{n}-{i}")
        _add(db, "adzuna", "a")
        db.commit()
        assert "licencia de Adzuna" in render_market_markdown(build_market_report(db, days=None))


def test_desktop_alert_names_adzuna(monkeypatch) -> None:
    sent: list[str] = []
    monkeypatch.setattr("jobradar.notifications.send_desktop_notification", lambda title, body: sent.append(body) or True)
    monkeypatch.setenv("DESKTOP_NOTIFICATIONS_ENABLED", "true")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    init_db()
    with get_session_factory()() as db:
        db.query(Job).delete()
        _add(db, "adzuna", "a")
        db.commit()
        send_daily_digest(db)
    assert "Adzuna" in sent[0]
