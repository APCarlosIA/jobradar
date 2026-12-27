"""Regresiones de la auditoría ponytail: cola de scoring, prefiltro, locks, auth por cookie, robots y perfil."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import jobradar.db as db_mod
from jobradar.config import get_settings
from jobradar.db import get_engine, get_session_factory, init_db
from jobradar.models import Job
from jobradar.profile.builder import ProfileSummary
from jobradar.profile.preferences import Preferences
from jobradar.scoring.prefilter import run_prefilter
from jobradar.scoring.providers.base import LLMProvider, ProviderError
from jobradar.scoring.scorer import MAX_SCORE_ATTEMPTS, score_pending_jobs
from jobradar.web.app import create_app


class _AlwaysFailsProvider(LLMProvider):
    name = "boom"

    def score_batch(self, prompt, *, system_instruction=None, max_output_tokens=None):
        raise ProviderError("JSON inválido")

    def generate_text(self, prompt, *, system_instruction=None, max_output_tokens=None):
        raise ProviderError("no")


def _job(i: int, **kw) -> Job:
    base = dict(
        source="test",
        dedup_key=f"k{i}",
        title="AI Engineer",
        company="Acme",
        location="Valencia",
        remote_type="hybrid",
        description="llm rag python",
        scoring_status="pending_score",
    )
    base.update(kw)
    return Job(**base)


def _reset_engine() -> None:
    db_mod._engine = None
    db_mod._SessionLocal = None


def test_failing_batch_leaves_queue_after_max_attempts(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'queue.db'}"
    init_db(db_url)
    summary = ProfileSummary(profile_hash="h")
    with get_session_factory(db_url)() as db:
        db.add_all(_job(i) for i in range(30))
        db.commit()
        for _ in range(MAX_SCORE_ATTEMPTS):
            score_pending_jobs(db, _AlwaysFailsProvider(), summary, Preferences(), max_batches=1)
        statuses = [j.scoring_status for j in db.query(Job).order_by(Job.id)]
        assert statuses[:25] == ["score_failed"] * 25
        # La siguiente ejecución ya avanza al resto de la cola
        score_pending_jobs(db, _AlwaysFailsProvider(), summary, Preferences(), max_batches=1)
        assert {j.score_attempts for j in db.query(Job).order_by(Job.id).offset(25)} == {1}
    get_engine(db_url).dispose()
    _reset_engine()


def test_prefilter_recheck_keeps_requeued_pending_score(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'prefilter.db'}"
    init_db(db_url)
    with get_session_factory(db_url)() as db:
        db.add(_job(1, score_total=80.0, verdict="aplicar"))
        db.commit()
        prefs = Preferences(target_roles=["AI Engineer"], locations={"allowed_cities": ["Valencia"]})
        run_prefilter(db, prefs, recheck_existing=True)
        assert db.query(Job).one().scoring_status == "pending_score"
    get_engine(db_url).dispose()
    _reset_engine()


def test_scheduled_refresh_skips_when_pipeline_busy(monkeypatch) -> None:
    from jobradar.web import scheduler
    from jobradar.web.refresh_manager import pipeline_lock

    calls: list[int] = []
    monkeypatch.setattr(scheduler, "run_ingestion", lambda *_a, **_kw: calls.append(1))
    with pipeline_lock:
        t = threading.Thread(target=scheduler.run_scheduled_refresh)
        t.start()
        t.join(timeout=5)
        assert not t.is_alive()
    assert calls == []


def test_robots_failure_expires_and_is_retried(monkeypatch) -> None:
    import httpx
    from types import SimpleNamespace
    from jobradar.sources import base as base_mod

    base_mod._ROBOTS_CACHE.clear()
    calls = {"n": 0}

    def _get(*_a, **_kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ConnectError("down")
        return SimpleNamespace(status_code=404, text="")

    monkeypatch.setattr("jobradar.sources.base.httpx.get", _get)
    url = "https://robots-ttl.example.com/jobs/1"
    assert base_mod.is_allowed_by_robots(url) is False
    assert base_mod.is_allowed_by_robots(url) is False  # aún en caché
    assert calls["n"] == 1
    origin = "https://robots-ttl.example.com"
    base_mod._ROBOTS_CACHE[origin] = (None, time.monotonic() - 1)  # caduca el fallo
    assert base_mod.is_allowed_by_robots(url) is True
    base_mod._ROBOTS_CACHE.clear()


def _client(tmp_path: Path, monkeypatch, name: str, **env: str) -> TestClient:
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / name}")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    _reset_engine()
    return TestClient(create_app())


def test_profile_save_requires_candidate_name(tmp_path, monkeypatch) -> None:
    with _client(tmp_path, monkeypatch, "name.db") as client:
        r = client.post("/profile", data={"candidate_name": "  "}, follow_redirects=False)
        assert r.status_code == 400
        assert "Nombre a ocultar" in r.text
    _reset_engine()


def test_scoring_and_generation_blocked_without_profile_text(tmp_path, monkeypatch) -> None:
    empty = tmp_path / "empty_profile"
    empty.mkdir()
    with _client(tmp_path, monkeypatch, "noprofile.db", PROFILE_DIR=str(empty)) as client:
        r = client.post("/actions/score", data={"provider_name": "gemini"}, follow_redirects=False)
        assert r.status_code == 303 and "Configura" in r.headers["location"].replace("%20", " ")
        with get_session_factory()() as db:
            job = _job(1, scoring_status="scored")
            db.add(job)
            db.commit()
            job_id = job.id
        r = client.post(f"/jobs/{job_id}/generate", data={"doc_type": "cover_letter"}, follow_redirects=False)
        assert r.status_code == 303 and "err=" in r.headers["location"]
    _reset_engine()


def test_ats_malformed_json_is_isolated_per_company(monkeypatch) -> None:
    from types import SimpleNamespace
    from jobradar.sources.ats import ATSSource

    ats = ATSSource()
    bad = SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: {"jobs": ["no-es-un-dict"]})
    monkeypatch.setattr(ats, "_http_get", lambda *_a, **_kw: bad)
    jobs, err = ats._fetch_entry({"provider": "greenhouse", "slug": "x", "company": "X"}, client=None)
    assert jobs == [] and err and err.startswith("greenhouse:x")


def test_manual_score_requeues_score_failed_with_zero_attempts(tmp_path, monkeypatch) -> None:
    with _client(tmp_path, monkeypatch, "retry.db", GEMINI_API_KEY="fake") as client:
        with get_session_factory()() as db:
            db.add(_job(1, scoring_status="score_failed", score_attempts=3))
            db.commit()
        monkeypatch.setattr("jobradar.web.routes.score_pending_jobs", lambda *_a, **_kw: 0)
        client.post("/actions/score", data={"provider_name": "gemini"}, follow_redirects=False)
        with get_session_factory()() as db:
            job = db.query(Job).filter(Job.dedup_key == "k1").one()
            assert job.scoring_status != "score_failed" and job.score_attempts == 0  # el prefiltro puede descartarla después
    _reset_engine()


def test_has_profile_text_needs_real_text_and_name(tmp_path: Path) -> None:
    from jobradar.profile.builder import has_profile_text

    pdir = tmp_path / "p"
    pdir.mkdir()
    (pdir / "cv.md").write_text("   \n", encoding="utf-8")  # fichero sin texto
    assert has_profile_text(pdir) is False
    (pdir / "cv.md").write_text("Python", encoding="utf-8")
    assert has_profile_text(pdir) is False  # anonimización activa sin nombre
    (pdir / "preferences.yaml").write_text("anonymize:\n  candidate_name: Ana Pérez\n", encoding="utf-8")
    assert has_profile_text(pdir) is True


def test_auth_non_ascii_token_and_cookie_do_not_crash(tmp_path, monkeypatch) -> None:
    with _client(tmp_path, monkeypatch, "auth.db", APP_AUTH_TOKEN="secret") as client:
        assert client.get("/?token=%C3%B1", follow_redirects=False).status_code == 401
        r = client.get("/?token=secret", follow_redirects=False)
        assert r.status_code == 303 and "secret" not in r.headers["set-cookie"]
    _reset_engine()


def test_sanitizer_hides_name_variants() -> None:
    from jobradar.profile.sanitizer import sanitize_profile_text

    text = "Ana Pérez, Pérez, Ana, Ana\nPerez, ANA  PÉREZ y Perezoso"
    out = sanitize_profile_text(text, candidate_name="Ana Pérez")
    assert "Pérez" not in out and "Perez," not in out and "Ana" not in out.replace("[CANDIDATO]", "")
    assert "Perezoso" in out  # no destroza palabras que solo empiezan igual


def test_foreign_host_blocked_without_token(tmp_path, monkeypatch) -> None:
    with _client(tmp_path, monkeypatch, "host.db") as client:
        assert client.get("/profile", headers={"host": "evil.example"}).status_code == 403
    _reset_engine()


def test_login_ticket_is_single_use(tmp_path, monkeypatch) -> None:
    from jobradar.web.app import mint_login_ticket

    with _client(tmp_path, monkeypatch, "ticket.db", APP_AUTH_TOKEN="secret") as client:
        t = mint_login_ticket()
        assert client.get(f"/?ticket={t}", follow_redirects=False).status_code == 303
        client.cookies.clear()
        assert client.get(f"/?ticket={t}", follow_redirects=False).status_code == 401
    _reset_engine()


def test_manual_fetch_rejects_private_peer(monkeypatch) -> None:
    from contextlib import contextmanager
    from types import SimpleNamespace

    from jobradar.sources import manual

    stream = SimpleNamespace(get_extra_info=lambda _k: ("127.0.0.1", 80))

    @contextmanager
    def fake_stream(*_a, **_kw):
        yield SimpleNamespace(extensions={"network_stream": stream}, status_code=200, headers={},
                              raise_for_status=lambda: None, iter_bytes=lambda **_k: iter([b"secret"]))

    monkeypatch.setattr(manual, "is_allowed_by_robots", lambda _u: True)
    monkeypatch.setattr(manual.httpx, "stream", fake_stream)
    body, err = manual._fetch_safe_html("https://rebind.example.com/x")
    assert body is None and err


def test_profile_text_cv_replaces_old_pdf(tmp_path, monkeypatch) -> None:
    pdir = tmp_path / "prof"
    pdir.mkdir()
    (pdir / "cv.pdf").write_bytes(b"%PDF-viejo")
    with _client(tmp_path, monkeypatch, "cv.db", PROFILE_DIR=str(pdir)) as client:
        r = client.post(
            "/profile",
            data={"candidate_name": "Ana Pérez", "target_roles": "Enfermera", "cv_text": "CV nuevo en texto"},
            follow_redirects=False,
        )
        assert r.status_code == 303
    assert not (pdir / "cv.pdf").exists() and "CV nuevo" in (pdir / "cv.md").read_text()
    _reset_engine()


def test_imap_failure_keeps_inbox_jobs(tmp_path, monkeypatch) -> None:
    from jobradar.sources import linkedin_email as le

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    monkeypatch.setenv("IMAP_USER", "u")
    monkeypatch.setenv("IMAP_PASSWORD", "p")
    get_settings.cache_clear()
    monkeypatch.setattr(le, "parse_linkedin_html", lambda *_a, **_k: ["job"])
    (inbox / "a.html").write_text("<html></html>")

    def boom(*_a, **_k):
        raise OSError("sin red")

    monkeypatch.setattr(le, "_open_imap_ssl", boom)
    src = le.LinkedInEmailSource(inbox_dir=inbox)
    assert src.fetch() == ["job"] and src.last_errors == ["imap (OSError)"]


def test_one_query_429_keeps_other_queries(monkeypatch) -> None:
    import httpx
    from types import SimpleNamespace

    from jobradar.sources.jobicy import JobicySource

    monkeypatch.setattr("jobradar.sources.jobicy.RateLimiter.wait", lambda self: None)
    calls = {"n": 0}

    def fake_get(url, **_kw):
        calls["n"] += 1
        if calls["n"] == 2:
            raise httpx.ConnectError("429")
        item = {"id": str(calls["n"]), "jobTitle": "AI Eng", "companyName": "X", "jobDescription": "d"}
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"jobs": [item]})

    monkeypatch.setattr("jobradar.sources.jobicy.httpx.get", fake_get)
    src = JobicySource()
    assert len(src.fetch()) == 3 and len(src.last_errors) == 1


_KEYS = {
    "ADZUNA_APP_ID": "x", "ADZUNA_APP_KEY": "x", "INFOJOBS_CLIENT_ID": "x", "INFOJOBS_CLIENT_SECRET": "x",
    "JOOBLE_API_KEY": "x", "RAPIDAPI_KEY": "x",
}  # fmt: skip


@pytest.mark.parametrize("name", ["adzuna", "infojobs", "jobicy", "jooble", "jsearch"])
def test_query_with_a_page_instead_of_json_keeps_the_others(tmp_path, monkeypatch, name) -> None:
    import importlib

    import httpx

    from jobradar.ingestion.pipeline import run_ingestion

    for key, value in _KEYS.items():
        monkeypatch.setenv(key, value)
    pdir = tmp_path / "roles"
    pdir.mkdir()
    (pdir / "preferences.yaml").write_text("target_roles: [Enfermera, Nurse]\nlocations: {country: España, allowed_cities: [Bilbao]}\n")
    monkeypatch.setenv("PROFILE_DIR", str(pdir))
    get_settings.cache_clear()
    module = importlib.import_module(f"jobradar.sources.{name}")
    source_class = next(c for c in vars(module).values() if getattr(c, "name", None) == name)
    monkeypatch.setattr("jobradar.sources.base.RateLimiter.wait", lambda self: None)
    calls = {"n": 0, "ok": True}
    job = {
        "id": "1", "title": "Enfermera", "jobTitle": "Enfermera", "job_title": "Enfermera", "author": {"name": "X"},
        "company": {"display_name": "X"} if name == "adzuna" else "X",
        "companyName": "X", "employer_name": "X", "link": "https://example.com/1", "redirect_url": "https://example.com/1",
        "job_apply_link": "https://example.com/1", "url": "https://example.com/1", "job_id": "1",
    }  # fmt: skip

    def reply(*_args, **_kw):
        calls["n"] += 1
        request = httpx.Request("GET", "https://example.com")
        if calls["ok"] and calls["n"] > 1:
            return httpx.Response(200, json={k: [job] for k in ("results", "offers", "jobs", "data")}, request=request)
        return httpx.Response(200, text="<html>Mantenimiento</html>", request=request)

    monkeypatch.setattr(httpx, "get", reply)
    monkeypatch.setattr(httpx, "post", reply)
    source = source_class()
    jobs = source.fetch()
    assert calls["n"] > 1 and jobs and len(source.last_errors) == 1

    calls["ok"] = False  # si fallan todas, la fuente consta como fallida
    db_url = f"sqlite:///{tmp_path / 'json.db'}"
    init_db(db_url)
    with get_session_factory(db_url)() as db:
        assert [run.status for run in run_ingestion(db, sources=[source_class()])] == ["error"]


def test_failed_telegram_does_not_mark_notified(tmp_path, monkeypatch) -> None:
    import httpx
    from jobradar.notifications import send_daily_digest

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:FAKE")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "9")
    monkeypatch.setenv("DESKTOP_NOTIFICATIONS_ENABLED", "false")
    get_settings.cache_clear()
    db_url = f"sqlite:///{tmp_path / 'tg.db'}"
    init_db(db_url)

    def boom(*_a, **_k):
        raise httpx.ConnectError("down")

    monkeypatch.setattr("jobradar.notifications.httpx.post", boom)
    with get_session_factory(db_url)() as db:
        db.add(_job(1, scoring_status="scored", verdict="aplicar", score_total=90.0))
        db.commit()
        out = send_daily_digest(db)
        assert out["count"] == 1 and out["telegram_sent"] is False
        assert db.query(Job).one().notified_at is None
    get_engine(db_url).dispose()
    _reset_engine()
