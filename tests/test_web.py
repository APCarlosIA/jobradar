"""Tests de rutas web, HTMX, kanban, gaps, entrada manual y scheduler seguro."""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from dotenv import dotenv_values
from fastapi.testclient import TestClient
from sqlalchemy import func, select

import jobradar.db as db_mod
from jobradar.config import Settings
from jobradar.config import RESOURCE_DIR, get_settings
from jobradar.db import get_engine, get_session_factory, init_db
from jobradar.fixtures_loader import load_sample_fixtures_if_empty
from jobradar.models import GeneratedDoc, Job, LlmUsage, ProjectProposal, SourceRun, SubScoresSchema
from jobradar.profile.preferences import WeightsConfig, load_preferences
from jobradar.scoring.providers.agy_cli import AgyCliProvider
from jobradar.scoring.providers.base import ProviderError
from jobradar.scoring.providers.gemini_api import GeminiApiProvider
from jobradar.scoring.providers.openai_compatible import OpenAICompatibleProvider
from jobradar.scoring.scorer import compute_weighted_score
from jobradar.scoring.prefilter import run_prefilter
from jobradar.web import routes
from jobradar.web.ai_settings import check_adzuna, save_source_keys
from jobradar.web.app import create_app
from jobradar.web.refresh_manager import RefreshManager
from jobradar.web.scheduler import get_scheduled_provider


def test_fixtures_load_is_idempotent(tmp_path) -> None:
    db_url = f"sqlite:///{tmp_path / 'test.db'}"
    init_db(db_url)
    factory = get_session_factory(db_url)

    with factory() as db:
        first = load_sample_fixtures_if_empty(db)
        second = load_sample_fixtures_if_empty(db)
        total = db.scalar(select(func.count(Job.id)))

    assert first == 5
    assert second == 0
    assert total == 5
    get_engine(db_url).dispose()


def test_scheduler_uses_only_the_chosen_provider(monkeypatch, caplog) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    get_settings.cache_clear()
    assert isinstance(get_scheduled_provider(), GeminiApiProvider)

    def forbidden(*_args, **_kwargs):
        raise AssertionError("no se ha elegido este proveedor")

    monkeypatch.setattr(GeminiApiProvider, "__init__", forbidden)
    monkeypatch.setenv("DEFAULT_LLM_PROVIDER", "compatible")
    get_settings.cache_clear()
    assert get_scheduled_provider() is None  # elegido, pero sin configurar
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:11434/v1")
    monkeypatch.setenv("LLM_MODEL", "m")
    get_settings.cache_clear()
    assert get_scheduled_provider().name == "compatible"

    monkeypatch.setattr(AgyCliProvider, "__init__", forbidden)
    monkeypatch.setenv("DEFAULT_LLM_PROVIDER", " AGY ")
    monkeypatch.setenv("AGY_BIN", "sh")  # existe: el motivo es que solo admite uso manual
    get_settings.cache_clear()
    caplog.set_level("INFO")
    assert get_scheduled_provider() is None
    assert "manual" in caplog.text


def test_full_web_flows_with_fixtures(tmp_path, monkeypatch) -> None:
    db_url = f"sqlite:///{tmp_path / 'web.db'}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    import jobradar.db as db_mod

    db_mod._engine = None
    db_mod._SessionLocal = None

    app = create_app()
    with TestClient(app) as client:
        assert client.get("/health").json() == {"status": "ok"}

        r_dash = client.get("/")
        assert r_dash.status_code == 200
        assert all(name in r_dash.text for name in ("Ferrolumen", "Tejado Azul", "Consultora Inventada"))

        # Filtro HTMX parcial
        r_partial = client.get("/jobs/partial?q=Ferrolumen")
        assert r_partial.status_code == 200
        assert "Ferrolumen" in r_partial.text
        assert "Tejado Azul" not in r_partial.text

        # Detalle y cambio kanban + notas
        r_detail = client.get("/jobs/1")
        assert r_detail.status_code == 200
        assert "Airflow" in r_detail.text

        r_status = client.post(
            "/jobs/1/status",
            data={"kanban_status": "aplicada", "notes": "CV enviado hoy"},
            follow_redirects=True,
        )
        assert r_status.status_code == 200
        assert "CV enviado hoy" in r_status.text

        # Vista Gaps
        r_gaps = client.get("/gaps")
        assert r_gaps.status_code == 200
        assert "Airflow" in r_gaps.text

        # Entrada manual
        r_manual_get = client.get("/manual")
        assert r_manual_get.status_code == 200
        r_manual_post = client.post(
            "/manual",
            data={
                "title": "Senior AI Agents Engineer",
                "company": "TestProduct",
                "location": "Remote (EU)",
                "description": "Python, MCP and RAG systems.",
            },
            follow_redirects=True,
        )
        assert r_manual_post.status_code == 200
        assert "TestProduct" in r_manual_post.text

        # Validación de doc_type inválido
        r_bad_doc = client.post(
            "/jobs/1/generate",
            data={"doc_type": "invalid", "provider_name": "gemini"},
        )
        assert r_bad_doc.status_code == 400

        # Patrón PRG en /actions/score
        r_score = client.post(
            "/actions/score",
            data={"provider_name": "gemini"},
            follow_redirects=False,
        )
        assert r_score.status_code == 303
        assert r_score.headers["location"].startswith("/?msg=")

        # Filtro por veredicto funciona en /jobs/partial
        r_verdict = client.get("/jobs/partial?verdict=aplicar")
        assert r_verdict.status_code == 200
        assert "Ferrolumen" in r_verdict.text
        assert "Consultora Inventada" not in r_verdict.text

    get_engine(db_url).dispose()
    db_mod._engine = None
    db_mod._SessionLocal = None


def test_web_max_days_filter(tmp_path, monkeypatch) -> None:
    db_url = f"sqlite:///{tmp_path / 'web_age.db'}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    import jobradar.db as db_mod

    db_mod._engine = None
    db_mod._SessionLocal = None

    app = create_app()
    with TestClient(app) as client:
        factory = get_session_factory(db_url)
        now = datetime.now(UTC)
        with factory() as db:
            db.add_all(
                [
                    Job(
                        source="remoteok",
                        dedup_key="recentco|ai engineer|remote eu",
                        title="AI Engineer Recent",
                        company="RecentCo",
                        location="Remote (EU)",
                        remote_type="remote",
                        description="Python & Agents",
                        scoring_status="pending_score",
                        posted_at=now - timedelta(days=5),
                    ),
                    Job(
                        source="remoteok",
                        dedup_key="midco|ai engineer|remote eu",
                        title="AI Engineer 20d",
                        company="MidAgeCo",
                        location="Remote (EU)",
                        remote_type="remote",
                        description="Python & Agents",
                        scoring_status="pending_score",
                        posted_at=now - timedelta(days=20),
                    ),
                    Job(
                        source="remoteok",
                        dedup_key="oldco|ai engineer|remote eu",
                        title="AI Engineer Old",
                        company="AncientCo",
                        location="Remote (EU)",
                        remote_type="remote",
                        description="Python & Agents",
                        scoring_status="pending_score",
                        posted_at=now - timedelta(days=45),
                    ),
                ]
            )
            db.commit()

        # Por defecto: máx. 30 días -> incluye 5d y 20d, excluye 45d
        r_default = client.get("/")
        assert r_default.status_code == 200
        assert "RecentCo" in r_default.text
        assert "MidAgeCo" in r_default.text
        assert "AncientCo" not in r_default.text

        # Máx. 7 días -> solo 5d
        r_7d = client.get("/jobs/partial?max_days=7")
        assert r_7d.status_code == 200
        assert "RecentCo" in r_7d.text
        assert "MidAgeCo" not in r_7d.text
        assert "AncientCo" not in r_7d.text

        # Cualquier fecha -> incluye todas
        r_all = client.get("/jobs/partial?max_days=all")
        assert r_all.status_code == 200
        assert "RecentCo" in r_all.text
        assert "MidAgeCo" in r_all.text
        assert "AncientCo" in r_all.text

    get_engine(db_url).dispose()
    db_mod._engine = None
    db_mod._SessionLocal = None


def test_web_pagination_sort_source_filter_prg_kanban_and_doc_download(tmp_path, monkeypatch) -> None:
    db_url = f"sqlite:///{tmp_path / 'web_t6.db'}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    import jobradar.db as db_mod
    import jobradar.web.routes as routes_mod
    from jobradar.models import GeneratedDoc
    from jobradar.scoring.providers.base import LLMProvider

    db_mod._engine = None
    db_mod._SessionLocal = None

    class _FakeGenProvider(LLMProvider):
        name = "fake"

        def score_batch(self, prompt: str):
            return []

        def generate_text(self, prompt: str) -> str:
            return "# Carta\n\nTexto honesto."

    monkeypatch.setattr(routes_mod, "get_provider", lambda _name=None: _FakeGenProvider())

    app = create_app()
    with TestClient(app) as client:
        # Dashboard incluye select de fuente y select de ordenación
        r_dash = client.get("/")
        assert 'name="source"' in r_dash.text
        assert 'name="sort"' in r_dash.text

        # Paginación real: per_page=2 devuelve solo 2 artículos pero muestra el total (5)
        r_p1 = client.get("/jobs/partial?per_page=2&page=1")
        assert r_p1.status_code == 200
        assert r_p1.text.count("<article") == 2
        assert "5" in r_p1.text

        r_p2 = client.get("/jobs/partial?per_page=2&page=2")
        assert r_p2.status_code == 200
        assert r_p2.text.count("<article") == 2

        # page > total_pages se acota a la última página en vez de devolver vacío (A-06)
        r_p99 = client.get("/jobs/partial?per_page=2&page=99")
        assert r_p99.status_code == 200
        assert r_p99.text.count("<article") == 1

        # Middleware anti-CSRF bloquea POST cross-origin y añade cabeceras de seguridad (A-04, A-16)
        assert r_dash.headers.get("x-content-type-options") == "nosniff"
        assert r_dash.headers.get("x-frame-options") == "DENY"
        r_csrf = client.post(
            "/jobs/1/kanban",
            data={"kanban_status": "descartada"},
            headers={"Origin": "https://evil.example.com"},
        )
        assert r_csrf.status_code == 403

        # Ordenación por salario
        r_sal = client.get("/jobs/partial?sort=salary")
        assert r_sal.status_code == 200

        # Cambio rápido de kanban desde tarjeta
        r_kb = client.post("/jobs/1/kanban", data={"kanban_status": "interesante"}, headers={"HX-Request": "true"})
        assert r_kb.status_code == 200
        r_det = client.get("/jobs/1")
        assert 'value="interesante" selected' in r_det.text

        # PRG (303) en POST /jobs/1/generate + descarga .md
        r_gen = client.post(
            "/jobs/1/generate",
            data={"doc_type": "gap_plan", "provider_name": "gemini"},
            follow_redirects=False,
        )
        assert r_gen.status_code == 303
        assert r_gen.headers["location"].startswith("/jobs/1")

        factory = get_session_factory(db_url)
        with factory() as db:
            doc = db.query(GeneratedDoc).filter_by(job_id=1).first()
            assert doc is not None
            doc_id = doc.id

        r_dl = client.get(f"/jobs/1/docs/{doc_id}/download")
        assert r_dl.status_code == 200
        assert "text/markdown" in r_dl.headers["content-type"]
        assert "Texto honesto." in r_dl.text

    get_engine(db_url).dispose()
    db_mod._engine = None
    db_mod._SessionLocal = None


def test_run_scheduled_refresh_scores_with_the_chosen_provider(tmp_path, monkeypatch) -> None:
    db_url = f"sqlite:///{tmp_path / 'sched.db'}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("GEMINI_API_KEY", "fake-gemini-key")
    import jobradar.db as db_mod
    import jobradar.web.scheduler as sched_mod
    from jobradar.models import JobScoreOutput, SubScoresSchema
    from jobradar.sources.base import RawJob

    db_mod._engine = None
    db_mod._SessionLocal = None
    init_db(db_url)

    class _FakeSource:
        name = "fake_sched"

        def fetch(self):
            return [
                RawJob(
                    source="fake_sched",
                    title="Applied AI Engineer",
                    company="SchedCo",
                    location="Remote (EU)",
                    remote_type="remote",
                    url="https://jobs.example.com/sched-1",
                    description="Python, LLM, RAG, MCP agents.",
                )
            ]

    monkeypatch.setattr("jobradar.ingestion.pipeline.get_default_sources", lambda: [_FakeSource()])

    class _FakeCompatible(OpenAICompatibleProvider):
        def score_batch(self, prompt: str):
            return [
                JobScoreOutput(
                    job_id=1,
                    score_total=82,
                    subpuntuaciones=SubScoresSchema(
                        encaje_tecnico=82,
                        codigo_agentes=85,
                        salario_vs_actual=80,
                        remoto_flexibilidad=90,
                        crecimiento_producto=80,
                    ),
                    razones=["Encaje fuerte"],
                    riesgos=[],
                    skills_que_faltan=[],
                    veredicto="aplicar",
                    comparacion_actual="Mejor que el puesto actual.",
                )
            ]

    monkeypatch.setenv("DEFAULT_LLM_PROVIDER", "compatible")
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:11434/v1")
    monkeypatch.setenv("LLM_MODEL", "m")
    get_settings.cache_clear()
    monkeypatch.setattr("jobradar.scoring.providers.OpenAICompatibleProvider", _FakeCompatible)
    sched_mod.run_scheduled_refresh()

    factory = get_session_factory(db_url)
    with factory() as db:
        job = db.query(Job).filter_by(company="SchedCo").first()
        assert job is not None
        assert job.scoring_status == "scored"
        assert job.scored_by_provider == "compatible"

    get_engine(db_url).dispose()
    db_mod._engine = None
    db_mod._SessionLocal = None


def test_csp_headers_and_offline_local_assets(tmp_path, monkeypatch) -> None:
    """B1: CSP estricta, Permissions-Policy, assets locales offline y cero scripts/handlers inline."""
    import re

    db_url = f"sqlite:///{tmp_path / 'csp.db'}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    import jobradar.db as db_mod

    db_mod._engine = None
    db_mod._SessionLocal = None

    app = create_app()
    with TestClient(app) as client:
        for path in ("/", "/jobs/1", "/gaps", "/manual"):
            resp = client.get(path)
            assert resp.status_code == 200, f"Fallo en {path}"

            csp = resp.headers.get("content-security-policy", "")
            assert "default-src 'none'" in csp
            assert "script-src 'self'" in csp
            assert "style-src 'self'" in csp
            assert "img-src 'self' data:" in csp
            assert "connect-src 'self'" in csp
            assert "form-action 'self'" in csp
            assert "font-src 'self'" in csp
            assert "base-uri 'self'" in csp
            assert "object-src 'none'" in csp
            assert "frame-ancestors 'none'" in csp
            assert "unsafe-inline" not in csp
            assert "unsafe-eval" not in csp

            assert resp.headers.get("permissions-policy")
            assert resp.headers.get("x-content-type-options") == "nosniff"
            assert resp.headers.get("x-frame-options") == "DENY"
            assert resp.headers.get("referrer-policy") == "same-origin"

            html = resp.text
            assert "cdn.tailwindcss.com" not in html
            assert "unpkg.com" not in html
            # Ningún bloque <script> sin atributo src=
            assert re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html, re.IGNORECASE) is None
            # Ningún manejador inline onsubmit=
            assert "onsubmit=" not in html.lower()

        # Configuración segura de HTMX presente en base.html
        dash_html = client.get("/").text
        assert 'name="htmx-config"' in dash_html
        assert '"includeIndicatorStyles": false' in dash_html or '"includeIndicatorStyles":false' in dash_html
        assert '"allowEval": false' in dash_html or '"allowEval":false' in dash_html
        assert '"selfRequestsOnly": true' in dash_html or '"selfRequestsOnly":true' in dash_html

        # Assets estáticos locales servidos correctamente
        for asset in ("/static/tailwind.css", "/static/htmx.min.js", "/static/app.js"):
            r_asset = client.get(asset)
            assert r_asset.status_code == 200, f"Asset no disponible: {asset}"
            assert len(r_asset.content) > 100

    get_engine(db_url).dispose()
    db_mod._engine = None
    db_mod._SessionLocal = None


def test_refresh_runs_in_background_prevents_overlap_and_exposes_status(tmp_path, monkeypatch) -> None:
    import threading
    import time

    db_url = f"sqlite:///{tmp_path / 'bg_refresh.db'}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    import jobradar.db as db_mod
    from jobradar.models import SourceRun

    db_mod._engine = None
    db_mod._SessionLocal = None
    init_db(db_url)

    started = threading.Event()
    release = threading.Event()
    run_calls = 0

    def _fake_run_ingestion(db, sources=None, on_progress=None, max_workers=6):
        nonlocal run_calls
        run_calls += 1
        started.set()
        release.wait(timeout=2.0)
        if on_progress:
            on_progress(1, 1, "fake_bg")
        return [SourceRun(source_name="fake_bg", status="ok", fetched_count=2, inserted_count=2, duplicate_count=0)]

    monkeypatch.setattr("jobradar.web.refresh_manager.run_ingestion", _fake_run_ingestion)
    monkeypatch.setattr("jobradar.web.refresh_manager.run_prefilter_if_needed", lambda db, prefs: (2, 0))

    app = create_app()
    with TestClient(app) as client:
        r1 = client.post("/actions/refresh", headers={"HX-Request": "true"})
        assert r1.status_code == 200
        assert "/actions/refresh/status" in r1.text
        assert started.wait(timeout=1.5)

        # Segundo clic simultáneo no debe duplicar la ejecución
        r2 = client.post("/actions/refresh", headers={"HX-Request": "true"})
        assert r2.status_code == 200
        assert "en curso" in r2.text.lower() or "actualizando" in r2.text.lower()

        release.set()

        # Esperar a que termine el hilo de fondo
        final_html = ""
        for _ in range(30):
            st = client.get("/actions/refresh/status")
            assert st.status_code == 200
            final_html = st.text
            if "hx-trigger" not in final_html:
                break
            time.sleep(0.05)

        assert "2 ofertas nuevas" in final_html
        assert run_calls == 1

    get_engine(db_url).dispose()
    db_mod._engine = None
    db_mod._SessionLocal = None


def test_strict_csrf_blocks_missing_headers_on_real_host_and_allows_valid_origin(tmp_path, monkeypatch) -> None:
    db_url = f"sqlite:///{tmp_path / 'csrf_strict.db'}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    import jobradar.db as db_mod

    db_mod._engine = None
    db_mod._SessionLocal = None

    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        # POST sin Origin, Referer ni Sec-Fetch-Site hacia host real -> 403
        r_blocked = client.post(
            "/jobs/1/kanban",
            data={"kanban_status": "interesante"},
        )
        assert r_blocked.status_code == 403

        # Con Sec-Fetch-Site: same-origin -> permitido
        r_ok = client.post(
            "/jobs/1/kanban",
            data={"kanban_status": "interesante"},
            headers={"Sec-Fetch-Site": "same-origin", "HX-Request": "true"},
        )
        assert r_ok.status_code == 200

    get_engine(db_url).dispose()
    db_mod._engine = None
    db_mod._SessionLocal = None


def test_optional_app_auth_token_protects_routes_except_health(tmp_path, monkeypatch) -> None:
    db_url = f"sqlite:///{tmp_path / 'auth_token.db'}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("APP_AUTH_TOKEN", "super-secret-token")
    import jobradar.db as db_mod

    db_mod._engine = None
    db_mod._SessionLocal = None

    app = create_app()
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/").status_code == 401
        assert client.get("/", headers={"Authorization": "Bearer wrong"}).status_code == 401
        assert client.get("/", headers={"Authorization": "Bearer super-secret-token"}).status_code == 200
        assert client.get("/", headers={"X-Auth-Token": "super-secret-token"}).status_code == 200
        # Navegador: ?token= una vez -> cookie HttpOnly -> acceso sin cabeceras
        assert client.get("/?token=wrong", follow_redirects=False).status_code == 401
        r_login = client.get("/?token=super-secret-token", follow_redirects=False)
        assert r_login.status_code == 303 and "httponly" in r_login.headers["set-cookie"].lower()
        assert client.get("/").status_code == 200

    get_engine(db_url).dispose()
    db_mod._engine = None
    db_mod._SessionLocal = None


def test_profile_onboarding_view_save_cv_upload_and_dashboard_banner(tmp_path, monkeypatch) -> None:
    import re

    db_url = f"sqlite:///{tmp_path / 'profile_ui.db'}"
    profile_dir = tmp_path / "profile_empty"
    profile_dir.mkdir()
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("PROFILE_DIR", str(profile_dir))
    import jobradar.db as db_mod

    db_mod._engine = None
    db_mod._SessionLocal = None

    app = create_app()
    with TestClient(app) as client:
        # Dashboard muestra aviso de onboarding cuando profile/ está vacío
        r_dash_empty = client.get("/")
        assert r_dash_empty.status_code == 200
        assert "/profile" in r_dash_empty.text
        assert "Configura tu perfil" in r_dash_empty.text

        # GET /profile cumple CSP estricta y sin scripts inline
        r_prof = client.get("/profile")
        assert r_prof.status_code == 200
        assert "default-src 'none'" in r_prof.headers.get("content-security-policy", "")
        assert re.search(r"<script(?![^>]*\bsrc=)[^>]*>", r_prof.text, re.IGNORECASE) is None

        # Pesos que no suman 100 -> 400 y no sobrescribe
        r_bad_weights = client.post(
            "/profile",
            data={
                "seniority": "Mid Python",
                "country": "España",
                "allowed_cities": "Madrid, Valencia",
                "remote_min_preference": "remote",
                "current_gross_eur": "30000",
                "min_target_gross_eur": "42000",
                "three_year_goal_eur": "65000",
                "w_encaje_tecnico": "50",
                "w_codigo_agentes": "50",
                "w_salario_vs_actual": "50",
                "w_remoto_flexibilidad": "10",
                "w_crecimiento_producto": "10",
            },
        )
        assert r_bad_weights.status_code == 400
        assert not (profile_dir / "preferences.yaml").exists()

        # Upload de PDF falso (sin firma %PDF-) -> 400
        r_bad_pdf = client.post(
            "/profile",
            data={
                "seniority": "Mid Python",
                "country": "España",
                "allowed_cities": "Madrid",
                "remote_min_preference": "remote",
                "current_gross_eur": "30000",
                "min_target_gross_eur": "42000",
                "three_year_goal_eur": "65000",
                "w_encaje_tecnico": "20",
                "w_codigo_agentes": "25",
                "w_salario_vs_actual": "25",
                "w_remoto_flexibilidad": "15",
                "w_crecimiento_producto": "15",
            },
            files={"cv_file": ("fake.pdf", b"NOT_A_REAL_PDF", "application/pdf")},
        )
        assert r_bad_pdf.status_code == 400

        # Guardado válido con CV .md + LinkedIn + Proyectos -> 303 y genera profile_summary.json
        r_ok = client.post(
            "/profile",
            data={
                "seniority": "Mid AI Engineer",
                "target_roles": "AI Engineer, Backend Engineer",
                "country": "España",
                "allowed_cities": "Zaragoza, Madrid",
                "allow_remote_spain": "on",
                "allow_remote_eu": "on",
                "remote_min_preference": "hybrid",
                "current_gross_eur": "28000",
                "min_target_gross_eur": "40000",
                "three_year_goal_eur": "65000",
                "w_encaje_tecnico": "20",
                "w_codigo_agentes": "25",
                "w_salario_vs_actual": "25",
                "w_remoto_flexibilidad": "15",
                "w_crecimiento_producto": "15",
                "want_more": "Python, FastAPI, RAG",
                "want_less": "Legacy PHP",
                "dealbreakers": "body-shop",
                "candidate_name": "Persona de Ejemplo",
                "keep_city": "Zaragoza, España",
                "keep_current_role": "AI Engineer",
                "linkedin_text": "Experiencia en Python y FastAPI.",
                "projects_text": "Job Radar: radar local con FastAPI y LLM.",
            },
            files={"cv_file": ("cv.md", b"# CV\nPython, FastAPI, Docker, RAG\n", "text/markdown")},
            follow_redirects=False,
        )
        assert r_ok.status_code == 303
        assert (profile_dir / "preferences.yaml").exists()
        assert (profile_dir / "cv.md").exists()
        assert (profile_dir / "linkedin.md").exists()
        assert (profile_dir / "projects.md").exists()
        assert (profile_dir / "profile_summary.json").exists()

        # Dashboard ya NO muestra aviso de onboarding
        r_dash_configured = client.get("/")
        assert "Configura tu perfil" not in r_dash_configured.text

    get_engine(db_url).dispose()
    db_mod._engine = None
    db_mod._SessionLocal = None


def test_profile_displays_saved_role_aliases() -> None:
    preferences = get_settings().profile_dir / "preferences.yaml"
    preferences.write_text("role_aliases: [Ingeniera de IA, AI Developer]\n", encoding="utf-8")

    with TestClient(create_app()) as client:
        response = client.get("/profile")

    assert response.status_code == 200
    assert re.search(r'<input[^>]*name="role_aliases"[^>]*value="Ingeniera de IA, AI Developer"', response.text)


@pytest.mark.parametrize(
    ("submitted", "expected"),
    [
        ("Ingeniera de IA, AI Developer\nEspecialista en IA", ["Ingeniera de IA", "AI Developer", "Especialista en IA"]),
        ("", []),
    ],
    ids=["with-aliases", "empty"],
)
def test_profile_saves_role_aliases(submitted: str, expected: list[str]) -> None:
    profile_dir = get_settings().profile_dir
    preferences = profile_dir / "preferences.yaml"
    preferences.write_text("role_aliases: [Alias anterior]\n", encoding="utf-8")

    with TestClient(create_app()) as client:
        response = client.post(
            "/profile",
            data={"target_roles": "AI Engineer", "candidate_name": "Test Person", "role_aliases": submitted},
            follow_redirects=False,
        )

    assert response.status_code == 303
    assert "role_aliases:" in preferences.read_text(encoding="utf-8")
    assert load_preferences(profile_dir).role_aliases == expected


@pytest.mark.parametrize(
    ("invalid_fields", "error"),
    [
        ({"current_gross_eur": "no es un importe"}, "Esto no parece un sueldo."),
        ({"w_encaje_tecnico": "50"}, "Los pesos de puntuación deben sumar 100"),
    ],
    ids=["invalid-salary", "invalid-weights"],
)
def test_profile_preserves_typed_role_aliases_on_validation_error(invalid_fields: dict[str, str], error: str) -> None:
    profile_dir = get_settings().profile_dir
    preferences = profile_dir / "preferences.yaml"
    preferences.write_text("role_aliases: [Alias anterior]\n", encoding="utf-8")

    with TestClient(create_app()) as client:
        response = client.post(
            "/profile",
            data={
                "target_roles": "AI Engineer",
                "candidate_name": "Test Person",
                "role_aliases": "Ingeniera de IA,  AI Developer",
                **invalid_fields,
            },
        )

    assert response.status_code == 400
    assert error in response.text
    assert re.search(r'<input[^>]*name="role_aliases"[^>]*value="Ingeniera de IA,  AI Developer"', response.text)
    assert load_preferences(profile_dir).role_aliases == ["Alias anterior"]


def test_quick_apply_pack_generates_missing_cover_letter_and_adapted_cv_only(tmp_path, monkeypatch) -> None:
    from jobradar.models import GeneratedDoc
    from jobradar.scoring.providers.base import LLMProvider

    db_url = f"sqlite:///{tmp_path / 'quick_pack.db'}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    import jobradar.db as db_mod

    db_mod._engine = None
    db_mod._SessionLocal = None

    calls: list[str] = []

    class _FakePackProvider(LLMProvider):
        name = "gemini"

        def score_batch(self, prompt: str):
            return []

        def generate_text(self, prompt: str, *, system_instruction=None, max_output_tokens=None) -> str:
            label = "cover_letter" if "carta de presentación" in (system_instruction or prompt).lower() else "adapted_cv"
            calls.append(label)
            return f"# Generado {label}"

    monkeypatch.setattr("jobradar.web.routes.get_provider", lambda _name: _FakePackProvider())

    app = create_app()
    with TestClient(app) as client:
        # 1ª vez: genera cover_letter + adapted_cv (2 llamadas)
        r1 = client.post(
            "/jobs/1/quick-pack",
            data={"provider_name": "gemini"},
            follow_redirects=False,
        )
        assert r1.status_code == 303
        assert len(calls) == 2

        # 2ª vez: ya existen ambos -> 0 llamadas LLM adicionales
        r2 = client.post(
            "/jobs/1/quick-pack",
            data={"provider_name": "gemini"},
            follow_redirects=False,
        )
        assert r2.status_code == 303
        assert len(calls) == 2

        factory = get_session_factory(db_url)
        with factory() as db:
            doc_types = {d.doc_type for d in db.scalars(select(GeneratedDoc).where(GeneratedDoc.job_id == 1)).all()}
        assert doc_types == {"cover_letter", "adapted_cv"}

    get_engine(db_url).dispose()
    db_mod._engine = None
    db_mod._SessionLocal = None


def test_market_radar_view_and_markdown_export_respect_strict_csp(tmp_path, monkeypatch) -> None:
    import re

    db_url = f"sqlite:///{tmp_path / 'market_web.db'}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    import jobradar.db as db_mod

    db_mod._engine = None
    db_mod._SessionLocal = None

    app = create_app()
    with TestClient(app) as client:
        r_mkt = client.get("/market?days=all")
        assert r_mkt.status_code == 200
        assert "default-src 'none'" in r_mkt.headers.get("content-security-policy", "")
        assert re.search(r"<script(?![^>]*\bsrc=)[^>]*>", r_mkt.text, re.IGNORECASE) is None
        assert "style=" not in r_mkt.text.lower()
        assert "Radar de Mercado" in r_mkt.text

        r_md = client.get("/market/export.md?days=all")
        assert r_md.status_code == 200
        assert "text/markdown" in r_md.headers.get("content-type", "")
        assert "# Radar de Mercado" in r_md.text

    get_engine(db_url).dispose()
    db_mod._engine = None
    db_mod._SessionLocal = None


def test_jobs_list_explains_capped_score_and_keeps_filters_in_url(tmp_path, monkeypatch) -> None:
    db_url = f"sqlite:///{tmp_path / 'baremo.db'}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("PROFILE_DIR", str(tmp_path))
    import jobradar.db as db_mod
    from jobradar.config import get_settings

    get_settings.cache_clear()
    db_mod._engine = None
    db_mod._SessionLocal = None
    prefs_file = tmp_path / "preferences.yaml"
    prefs_file.write_text("{}", encoding="utf-8")

    with TestClient(create_app()) as client:
        with get_session_factory(db_url)() as db:
            db.add(
                Job(
                    source="test", dedup_key="tope", title="Oferta con tope", company="Acme",
                    scoring_status="scored", score_total=45.0, verdict="guardar",
                    subscores_json='{"encaje_tecnico": 90, "codigo_agentes": 25, "salario_vs_actual": 90, '
                    '"remoto_flexibilidad": 90, "crecimiento_producto": 90}',
                )
            )
            db.commit()

        r = client.get("/jobs/partial?q=tope&max_days=30&sort=score")
        assert r.headers["HX-Replace-Url"] == "/?q=tope"
        assert "pero se queda en 45 porque «Trabajo que quieres» no llega al mínimo" in r.text

        # Con otros pesos la nota guardada ya no corresponde: se avisa y no se inventa un tope
        prefs_file.write_text(
            "weights: {encaje_tecnico: 0, codigo_agentes: 100, salario_vs_actual: 0, "
            "remoto_flexibilidad: 0, crecimiento_producto: 0}",
            encoding="utf-8",
        )
        r = client.get("/jobs/partial")
        assert "Has cambiado tus pesos" in r.text and "Sumaría" not in r.text

        prefs_file.write_text("weights: [mal", encoding="utf-8")
        r = client.get("/")
        assert r.status_code == 200 and "preferences.yaml" in r.text and "Oferta con tope" in r.text
    get_settings.cache_clear()


def test_job_detail_explains_score_and_manual_error_keeps_input(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'detail.db'}")
    empty_profile = tmp_path / "profile"
    empty_profile.mkdir()
    monkeypatch.setenv("PROFILE_DIR", str(empty_profile))
    get_settings.cache_clear()
    monkeypatch.setattr(db_mod, "_engine", None)
    monkeypatch.setattr(db_mod, "_SessionLocal", None)
    with TestClient(create_app()) as client:
        with get_session_factory()() as db:
            job = Job(
                source="remoteok", dedup_key="k", title="AI Engineer", company="Acme", location="US",
                description="x", scoring_status="scored", verdict="aplicar", score_total=42.0,
                subscores_json=json.dumps({
                    "encaje_tecnico": 90, "codigo_agentes": 90, "salario_vs_actual": 90,
                    "remoto_flexibilidad": 20, "crecimiento_producto": 90,
                }),
            )
            db.add(job)
            db.commit()
            job_id = job.id
        detail = client.get(f"/jobs/{job_id}").text
        assert "pero se queda en 42" in detail and "style=" not in detail

        def _fail(**_kwargs):
            raise ValueError("fallo simulado")

        monkeypatch.setattr("jobradar.web.routes.build_manual_job", _fail)
        failed = client.post("/manual", data={"title": "", "company": "Acme", "description": "Texto largo"}).text
        assert "No se ha guardado la oferta" in failed and "Texto largo" in failed
    get_settings.cache_clear()


def test_dashboard_warns_only_about_failures_in_last_search(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'runs.db'}")
    get_settings.cache_clear()
    monkeypatch.setattr(db_mod, "_engine", None)
    monkeypatch.setattr(db_mod, "_SessionLocal", None)
    now = datetime.now(UTC)
    with TestClient(create_app()) as client:
        with get_session_factory()() as db:
            old = now - timedelta(days=2)
            db.add(SourceRun(source_name="desactivada", started_at=old, status="error", error_message="x"))
            db.add(SourceRun(source_name="recuperada", started_at=old, status="error", error_message="x"))
            db.add(SourceRun(source_name="caida", started_at=now, status="error", error_message="x"))
            db.add(SourceRun(source_name="recuperada", started_at=now, status="ok"))
            db.add_all([SourceRun(source_name=f"fuente{i}", started_at=now, status="ok") for i in range(12)])
            db.commit()
        html = client.get("/").text
        assert "No se pudo consultar caida" in html
        assert "No se pudo consultar recuperada" not in html and "desactivada" not in html
    get_settings.cache_clear()


def test_salary_is_never_rounded_away() -> None:
    macros = create_app().state.templates.env.get_template("partials/macros.html").module

    def salary(low, high) -> str:
        job = Job(salary_min=low, salary_max=high, salary_currency="EUR", salary_is_estimated=False)
        return " ".join(macros.salary(job).split())

    assert salary(75000, 115000) == "75 a 115 mil €"
    assert salary(30500, 30900) == "30.500 a 30.900 €"
    assert salary(900, 1200) == "900 a 1.200 €"
    assert salary(40000, None) == "40 mil €"
    assert salary(None, 40000) == "Hasta 40 mil €"


def test_market_draws_no_salary_range_with_two_offers(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'market.db'}")
    get_settings.cache_clear()
    monkeypatch.setattr(db_mod, "_engine", None)
    monkeypatch.setattr(db_mod, "_SessionLocal", None)
    build = routes.build_market_report

    def two_salaries(*args, **kwargs) -> dict:
        two = {"count": 2, "median": 30000, "p25": 20000, "p75": 20000}
        none = {"count": 0, "median": 0, "p25": 0, "p75": 0}
        return {**build(*args, **kwargs), "salaries_published": two, "salaries_estimated": none}

    monkeypatch.setattr(routes, "build_market_report", two_salaries)
    with TestClient(create_app()) as client:
        html = client.get("/market").text
    assert "Muy pocos salarios" in html and "Las barras van" not in html


def test_saving_profile_recalculates_stored_scores(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'recalc.db'}")
    get_settings.cache_clear()
    monkeypatch.setattr(db_mod, "_engine", None)
    monkeypatch.setattr(db_mod, "_SessionLocal", None)
    sub = {"encaje_tecnico": 60, "codigo_agentes": 90, "salario_vs_actual": 80,
           "remoto_flexibilidad": 70, "crecimiento_producto": 50}

    def save(client, **weights) -> str:
        data = {"candidate_name": "Test Person", "target_roles": "AI Engineer", **{f"w_{k}": weights.get(k, 0) for k in sub}}
        return client.post("/profile", data=data).text

    with TestClient(create_app()) as client:
        with get_session_factory()() as db:
            job = Job(source="test", external_id="recalc", title="AI Engineer", company="Acme",
                      dedup_key="recalc", scoring_status="scored", score_total=1.0, verdict="guardar",
                      subscores_json=json.dumps(sub))
            db.add(job)
            db.commit()
            job_id = job.id

        def score() -> float:
            with get_session_factory()() as db:
                return db.get(Job, job_id).score_total

        assert "1 nota recalculada." in save(client, codigo_agentes=100)
        assert score() == 90.0

        assert routes.pipeline_lock.acquire(blocking=False)
        try:
            assert "Hay una búsqueda o puntuación en curso" in save(client, salario_vs_actual=100)
        finally:
            routes.pipeline_lock.release()
        assert score() == 90.0

        save(client, salario_vs_actual=100)
        assert score() == 80.0
        save(client, salario_vs_actual=90)  # no suma 100: se rechaza y la nota no cambia
        assert score() == 80.0
    get_settings.cache_clear()


_AI_POSTS = [
    ("/actions/score", {}),
    ("/jobs/1/generate", {"doc_type": "cover_letter"}),
    ("/jobs/1/quick-pack", {}),
    ("/gaps/projects/generate", {"custom_goal": "practicar"}),
]


def _ai_client(tmp_path, monkeypatch, **env: str) -> TestClient:
    for key, value in {"DATABASE_URL": f"sqlite:///{tmp_path / 'ai.db'}", **env}.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    monkeypatch.setattr(db_mod, "_engine", None)
    monkeypatch.setattr(db_mod, "_SessionLocal", None)
    return TestClient(create_app())


def test_ai_actions_without_provider_name_use_the_configured_one(tmp_path, monkeypatch) -> None:
    calls: list[str] = []

    class _Fake(OpenAICompatibleProvider):
        def _complete(self, prompt: str, system_instruction: str | None = None) -> str:
            calls.append(self.name)
            return "[]"

    def forbidden(*_args, **_kwargs):
        raise AssertionError("Gemini no es el elegido")

    monkeypatch.setattr("jobradar.scoring.providers.OpenAICompatibleProvider", _Fake)
    monkeypatch.setattr(GeminiApiProvider, "__init__", forbidden)
    env = {
        "DEFAULT_LLM_PROVIDER": "compatible",
        "LLM_BASE_URL": "http://127.0.0.1:11434/v1",
        "LLM_MODEL": "m",
        "GEMINI_API_KEY": "fake",
    }
    with _ai_client(tmp_path, monkeypatch, **env) as client:
        with get_session_factory()() as db:
            job = db.get(Job, 1)
            job.scoring_status, job.score_hash = "pending_score", None
            db.commit()
        monkeypatch.setattr(routes, "run_prefilter_if_needed", lambda *_a: None)
        for url, data in _AI_POSTS:
            calls.clear()
            assert client.post(url, data=data).status_code == 200, url
            assert calls and set(calls) == {"compatible"}, url


def test_ai_actions_show_unknown_or_unconfigured_provider(tmp_path, monkeypatch) -> None:
    from jobradar.web.refresh_manager import pipeline_lock

    # El elegido está a medias y hay otra clave guardada: no se puede usar en su lugar
    env = {"DEFAULT_LLM_PROVIDER": "compatible", "GEMINI_API_KEY": "fake"}
    with _ai_client(tmp_path, monkeypatch, **env) as client:
        for url, data in _AI_POSTS:
            unknown = client.post(url, data={**data, "provider_name": "desconocido"})
            assert unknown.status_code == 200 and "IA desconocida" in unknown.text, url
            unset = client.post(url, data=data)
            assert unset.status_code == 200 and "LLM_BASE_URL" in unset.text, url
            assert not pipeline_lock.locked()


def _options(html: str) -> list[tuple[str, bool]]:
    import re

    select_html = re.search(r'<select name="provider_name".*?</select>', html, flags=re.DOTALL)
    found = re.findall(r'<option value="([^"]*)"([^>]*)>', select_html.group()) if select_html else []
    return [(value, "selected" in attrs) for value, attrs in found]


def test_dropdowns_offer_only_configured_providers(tmp_path, monkeypatch) -> None:
    pages = ("/", "/jobs/1", "/gaps")
    with _ai_client(tmp_path, monkeypatch) as client:
        for page in pages:
            text = client.get(page).text
            assert "No hay ninguna IA conectada" in text and 'name="provider_name"' not in text

        monkeypatch.setenv("GEMINI_API_KEY", "fake")
        monkeypatch.setenv("GROQ_API_KEY", "fake")
        monkeypatch.setenv("DEFAULT_LLM_PROVIDER", "Groq")
        get_settings.cache_clear()
        for page in pages:
            assert _options(client.get(page).text) == [("gemini", False), ("groq", True)]

        # Con el elegido sin conectar, el navegador marcaría la primera opción: otra IA recibiría el CV
        monkeypatch.setenv("DEFAULT_LLM_PROVIDER", "compatible")
        get_settings.cache_clear()
        for page in (*pages, "/jobs/1?provider=desconocido"):
            assert _options(client.get(page).text) == [("", True), ("gemini", False), ("groq", False)]


def test_invalid_punycode_host_does_not_break_the_pages(tmp_path, monkeypatch) -> None:
    env = {"DEFAULT_LLM_PROVIDER": "compatible", "LLM_BASE_URL": "https://xn--a/v1", "LLM_MODEL": "m"}
    with _ai_client(tmp_path, monkeypatch, **env) as client:
        for page in ("/", "/jobs/1", "/gaps"):
            assert client.get(page).status_code == 200, page
        for url, data in _AI_POSTS:
            reply = client.post(url, data=data)
            assert reply.status_code == 200 and "LLM_BASE_URL" in reply.text, url


@pytest.mark.parametrize("env", [{"DEFAULT_LLM_PROVIDER": "agy", "AGY_BIN": "sh"}, {"DEFAULT_LLM_PROVIDER": "gemini"}])
def test_scheduled_digest_does_not_depend_on_the_ai(tmp_path, monkeypatch, env) -> None:
    import jobradar.web.scheduler as sched_mod

    sent: list[bool] = []
    monkeypatch.setattr("jobradar.ingestion.pipeline.get_default_sources", list)
    monkeypatch.setattr(sched_mod, "has_alert_channel_configured", lambda: True)
    monkeypatch.setattr(sched_mod, "send_daily_digest", lambda _db: sent.append(True) or {"count": 0})
    with _ai_client(tmp_path, monkeypatch, **env):
        sched_mod.run_scheduled_refresh()
        assert sent == [True]
        monkeypatch.setattr(sched_mod, "has_alert_channel_configured", lambda: False)
        sched_mod.run_scheduled_refresh()
        assert sent == [True]


@pytest.fixture
def sample_web(tmp_path, monkeypatch):
    """Cliente con las cinco ofertas de ejemplo y su fábrica de sesiones."""
    db_url = f"sqlite:///{tmp_path / 'samples.db'}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    monkeypatch.setattr(db_mod, "_engine", None)
    monkeypatch.setattr(db_mod, "_SessionLocal", None)
    with TestClient(create_app()) as client:
        yield client, get_session_factory(db_url)
    get_engine(db_url).dispose()


@pytest.mark.parametrize(
    ("base_url", "label"),
    [("http://127.0.0.1:11434/v1", "Modelo local"), ("https://api.example.com/v1", "Otra API"), ("", "Otra API")],
)
def test_pages_name_the_compatible_provider_for_people(sample_web, monkeypatch, base_url, label) -> None:
    client, factory = sample_web
    monkeypatch.setenv("LLM_BASE_URL", base_url)
    monkeypatch.setenv("LLM_MODEL", "m")
    get_settings.cache_clear()
    with factory() as db:
        job = db.scalars(select(Job).where(Job.scoring_status == "scored")).first()
        job.scored_by_provider = "compatible"
        db.add(GeneratedDoc(job_id=job.id, doc_type="gap_plan", content_md="Plan", provider="compatible"))
        db.add(ProjectProposal(title="Proyecto", summary="Resumen", provider="compatible"))
        today = datetime.now(UTC).strftime("%Y-%m-%d")
        db.add(LlmUsage(provider="compatible", usage_date=today, requests_count=1, jobs_scored_count=1))
        db.commit()
        job_id = job.id

    dashboard = client.get("/").text
    assert f"IA hoy, {label}: 1 oferta puntuada en 1 petición." in dashboard
    detail = client.get(f"/jobs/{job_id}").text
    assert f"Puntuada con {label}" in detail
    assert f"Plan para lo que te falta, con {label}" in detail
    gaps = client.get("/gaps").text
    assert f"Propuesto con {label}" in gaps
    assert "Compatible" not in dashboard + detail + gaps


def test_score_message_names_the_provider_for_people(sample_web, monkeypatch) -> None:
    client, _ = sample_web
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:11434/v1")
    monkeypatch.setenv("LLM_MODEL", "m")
    get_settings.cache_clear()
    monkeypatch.setattr(routes, "score_pending_jobs", lambda *_args, **_kwargs: 1)
    monkeypatch.setattr(routes, "generate_project_proposals", lambda *_args, **_kwargs: [])
    page = client.post("/actions/score", data={"provider_name": "compatible"}).text
    assert "Puntuación con Modelo local: 1 oferta evaluada." in page
    page = client.post("/gaps/projects/generate", data={"provider_name": "compatible"}).text
    assert "propuestos con Modelo local." in page


def test_pages_call_sample_offers_examples(sample_web) -> None:
    client, factory = sample_web
    dashboard = client.get("/").text
    assert dashboard.count('<option value="fixture:" >ejemplo</option>') == 1
    assert dashboard.count("(ejemplo)") == 5
    assert client.get("/?source=fixture:").text.count("(ejemplo)") == 5
    with factory() as db:
        job_id = db.scalar(select(Job.id).where(Job.scoring_status == "scored"))
    detail = client.get(f"/jobs/{job_id}").text
    assert "Nota de ejemplo" in detail
    market = client.get("/market").text
    export = client.get("/market/export.md").text
    assert export.count("- **ejemplo**: 5 ofertas") == 1
    for page in (dashboard.replace('value="fixture:"', ""), detail, market, export):
        assert "fixture" not in page.lower()


def test_sample_totals_are_the_ones_the_app_computes() -> None:
    samples = json.loads((RESOURCE_DIR / "fixtures" / "sample_jobs.json").read_text(encoding="utf-8"))
    scored = [s for s in samples if s["scoring_status"] == "scored"]
    assert len(scored) == 4
    for item in scored:
        expected = compute_weighted_score(SubScoresSchema(**item["subscores"]), WeightsConfig(), item["verdict"])
        assert item["score_total"] == expected, item["title"]


def test_save_adzuna_keys_and_keep_blank(tmp_path) -> None:
    env = tmp_path / ".env"
    save_source_keys({"ADZUNA_APP_ID": "abc", "ADZUNA_APP_KEY": "secreto123"}, env)
    save_source_keys({"ADZUNA_APP_ID": "def"}, env)
    assert dotenv_values(env) == {"ADZUNA_APP_ID": "def", "ADZUNA_APP_KEY": "secreto123"}
    with pytest.raises(ProviderError):
        save_source_keys({"AGY_BIN": "x"}, env)


def test_check_adzuna_never_leaks_key(monkeypatch, caplog) -> None:
    caplog.set_level(logging.INFO)

    def rejected(url, **kwargs):
        return httpx.Response(401, request=httpx.Request("GET", url, params=kwargs["params"]))

    monkeypatch.setattr(httpx, "get", rejected)
    with pytest.raises(ProviderError) as exc:
        check_adzuna("abc", "secreto123")
    assert "secreto123" not in str(exc.value) + caplog.text


def test_httpx_does_not_log_urls_with_keys(caplog) -> None:
    caplog.set_level(logging.INFO)
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200))) as http:
        http.get("https://api.adzuna.com/x", params={"app_key": "secreto123"})
    assert "secreto123" not in caplog.text


def test_connections_page_saves_adzuna_without_showing_it(monkeypatch, tmp_path) -> None:
    env = tmp_path / ".env"
    monkeypatch.setattr(routes, "ENV_FILE", env)
    with TestClient(create_app(), base_url="http://127.0.0.1:8000") as client:
        client.headers["origin"] = "http://127.0.0.1:8000"
        page = client.get("/ai").text
        assert "Ofertas: Adzuna" in page and "Conexiones" in page
        missing = client.post("/sources", data={"app_id": "solo-id", "app_key": ""})
        assert missing.status_code == 400 and not env.exists()
        saved = client.post("/sources", data={"app_id": "mi-id", "app_key": "secreto123"}, follow_redirects=False)
        monkeypatch.setitem(Settings.model_config, "env_file", env)
        get_settings.cache_clear()
        after = client.get("/ai").text
        assert "Guardada" in after and "secreto123" not in after
        assert saved.status_code == 303
    assert dotenv_values(env)["ADZUNA_APP_KEY"] == "secreto123"


def test_empty_reason_missing_key() -> None:
    init_db()
    with get_session_factory()() as db:
        reasons = routes.explain_empty_list(db, load_preferences())
    assert [link for text, link in reasons if "Adzuna" in text] == ["/ai"]


def test_empty_reason_no_city() -> None:
    init_db()
    prefs = load_preferences()
    prefs.locations.allowed_cities = []
    with get_session_factory()() as db:
        reasons = routes.explain_empty_list(db, prefs)
    assert any("ciudad" in text and link == "/profile" for text, link in reasons)


def test_empty_reason_discarded_is_shown_on_the_list() -> None:
    with TestClient(create_app(), base_url="http://127.0.0.1:8000") as client:
        with get_session_factory()() as db:
            db.query(Job).delete()
            for n in range(3):
                db.add(Job(source="x", external_id=str(n), dedup_key=f"d{n}", canonical_url=f"https://x.test/{n}",
                           title="T", company="C", location="L", remote_type="onsite", scoring_status="filtered_out",
                           prefilter_reason=f"Empresa en lista negra: {n}"))
            db.commit()
        page = client.get("/").text
    assert "3 ofertas descartadas" in page and "Empresa en lista negra (3)" in page


def test_pages_use_texts_for_any_trade() -> None:
    with TestClient(create_app(), base_url="http://127.0.0.1:8000") as client:
        with get_session_factory()() as db:
            db.add(ProjectProposal(title="Práctica", summary="Resumen de la propuesta", tech_stack_json='["Excel"]'))
            db.commit()
        profile = client.get("/profile").text
        home = client.get("/").text
        gaps = client.get("/gaps").text
    for text in ("Encaje con tu experiencia", "Empresa y futuro", "Tareas o herramientas que quieres hacer más",
                 "Tareas o herramientas que quieres evitar", "Proyectos, prácticas y formación"):
        assert text in profile
    assert "tecnologías detectadas" not in profile
    assert "Puesto, empresa o palabra clave" in home
    for text in ("Pide propuestas", "3 propuestas", "Herramientas:"):
        assert text in gaps


def test_adzuna_offers_carry_their_label() -> None:
    with TestClient(create_app(), base_url="http://127.0.0.1:8000") as client:
        with get_session_factory()() as db:
            db.query(Job).delete()
            job = Job(source="adzuna", external_id="1", dedup_key="adz", canonical_url="https://x.test/adz",
                      title="Administrativo", company="C", location="Madrid", remote_type="onsite",
                      posted_at=datetime.now(UTC), scoring_status="pending_score")
            db.add(job)
            db.commit()
            job_id = job.id
        home = client.get("/").text
        detail = client.get(f"/jobs/{job_id}").text
    for page in (home, detail):
        assert re.search(r'href="https://www\.adzuna\.es"[^>]*class="[^"]*adzuna-label[^"]*"[^>]*>Adzuna<', page)
    assert "comprueba que sigue abierta" in detail.lower()


def test_adzuna_label_has_the_required_size() -> None:
    css = (RESOURCE_DIR / "src/jobradar/web/static/tailwind.css").read_text(encoding="utf-8")
    rule = re.search(r"\.adzuna-label\{([^}]*)\}", css)
    assert rule and "min-width:116px" in rule.group(1) and "min-height:23px" in rule.group(1)


def test_regional_offer_cites_its_source() -> None:
    with TestClient(create_app(), base_url="http://127.0.0.1:8000") as client:
        with get_session_factory()() as db:
            job = Job(source="ecyl", external_id="1", dedup_key="ecyl|1", canonical_url="https://empleo.jcyl.es/1",
                      title="Administrativo", company="No indicada", location="León, León, España",
                      remote_type="onsite", posted_at=datetime(2026, 12, 20, tzinfo=UTC),
                      fetched_at=datetime(2026, 12, 28, tzinfo=UTC), scoring_status="pending_score")
            db.add(job)
            db.commit()
            job_id = job.id
        detail = client.get(f"/jobs/{job_id}").text
    assert "Junta de Castilla y León (CC BY 4.0)" in detail
    assert "Oferta del 20/12/2026, consultada el 28/12/2026" in detail
    assert 'href="https://empleo.jcyl.es/1"' in detail


def test_profile_suggests_catalan_roles() -> None:
    preferences = get_settings().profile_dir / "preferences.yaml"
    with TestClient(create_app(), base_url="http://127.0.0.1:8000") as client:
        page = client.get("/profile").text
        assert "añade el nombre de la provincia" in page and "Administratiu" not in page
        preferences.write_text("target_roles: [Administrativo]\nlocations: {allowed_cities: [Girona]}\n", encoding="utf-8")
        assert "Administratiu" in client.get("/profile").text


def _job_from(source: str, status: str = "scored", tag: str = "") -> int:
    with get_session_factory()() as db:
        job = Job(source=source, external_id=source + status + tag, dedup_key=source + status + tag,
                  canonical_url=f"https://x.test/{source}/{status}{tag}", title="Administrativo", company="C",
                  location="Madrid", remote_type="onsite", description="Corta", scoring_status=status,
                  score_total=50.0, score_attempts=2)
        db.add(job)
        db.commit()
        return job.id


def _stored(job_id: int) -> tuple[str, str, int]:
    with get_session_factory()() as db:
        job = db.get(Job, job_id)
        return job.description, job.scoring_status, job.score_attempts


def _paste_prefs(extra: str = "") -> None:
    (get_settings().profile_dir / "preferences.yaml").write_text(
        "target_roles: [Administrativo]\nlocations: {allowed_cities: [Madrid]}\n" + extra, encoding="utf-8"
    )


def test_pasting_does_not_revive_an_offer_discarded_while_waiting(monkeypatch) -> None:
    with TestClient(create_app(), base_url="http://127.0.0.1:8000") as client:
        client.headers["origin"] = "http://127.0.0.1:8000"
        _paste_prefs()
        job_id = _job_from("adzuna", tag="race")

        class DiscardsBeforeGranting:
            def acquire(self, blocking: bool = True) -> bool:
                with get_session_factory()() as db:
                    db.get(Job, job_id).scoring_status = "filtered_out"
                    db.commit()
                return True

            def release(self) -> None:
                pass

        monkeypatch.setattr(routes, "pipeline_lock", DiscardsBeforeGranting())
        reply = client.post(f"/jobs/{job_id}/description", data={"description": "Nuevo"})
    assert reply.status_code == 400
    assert _stored(job_id) == ("Corta", "filtered_out", 2)


def test_pasted_text_replaces_a_short_note_and_queues_scoring() -> None:
    with TestClient(create_app(), base_url="http://127.0.0.1:8000") as client:
        client.headers["origin"] = "http://127.0.0.1:8000"
        _paste_prefs()
        job_id = _job_from("adzuna")
        page = client.get(f"/jobs/{job_id}").text
        assert "Nota con poca información: abre la oferta original" in page
        assert f'action="/jobs/{job_id}/description"' in page
        for bad in ("   ", "x" * 20_001):
            client.post(f"/jobs/{job_id}/description", data={"description": bad})
            assert _stored(job_id) == ("Corta", "scored", 2)
        client.post(f"/jobs/{job_id}/description", data={"description": "Texto completo.\r\n" + "y" * 700})
        description, status, attempts = _stored(job_id)
        assert description.startswith("Texto completo.\ny") and (status, attempts) == ("pending_score", 0)
        assert "Nota con poca información" not in client.get(f"/jobs/{job_id}").text


def test_pasting_text_is_limited_to_short_sources_that_passed_the_rules() -> None:
    with TestClient(create_app(), base_url="http://127.0.0.1:8000") as client:
        client.headers["origin"] = "http://127.0.0.1:8000"
        other = _job_from("remotive")
        assert client.post(f"/jobs/{other}/description", data={"description": "x"}).status_code == 400
        assert "/description" not in client.get(f"/jobs/{other}").text
        discarded = _job_from("jooble", "filtered_out")
        assert client.post(f"/jobs/{discarded}/description", data={"description": "x"}).status_code == 400
        assert "/description" not in client.get(f"/jobs/{discarded}").text


def test_detail_says_what_the_job_is_about_only_when_known() -> None:
    with TestClient(create_app(), base_url="http://127.0.0.1:8000") as client:
        job_id = _job_from("himalayas")
        assert "De qué va el puesto" not in client.get(f"/jobs/{job_id}").text
        with get_session_factory()() as db:
            db.get(Job, job_id).role_summary = "Atenderá el teléfono y archivará facturas."
            db.commit()
        page = client.get(f"/jobs/{job_id}").text
    assert "De qué va el puesto" in page and "archivará facturas" in page


def test_connections_page_guides_the_other_keys_without_showing_them(monkeypatch, tmp_path) -> None:
    env = tmp_path / ".env"
    monkeypatch.setattr(routes, "ENV_FILE", env)
    with TestClient(create_app(), base_url="http://127.0.0.1:8000") as client:
        client.headers["origin"] = "http://127.0.0.1:8000"
        page = client.get("/ai").text
        for link in ("jooble.org/api/about", "developer.infojobs.net", "rapidapi.com"):
            assert link in page
        data = {"jooble_key": "jooble-secreto", "infojobs_id": "ij-id", "infojobs_secret": "ij-secreto",
                "rapidapi_key": "rapid-secreto"}
        saved = client.post("/sources", data=data, follow_redirects=False)
        assert saved.status_code == 303
        monkeypatch.setattr(routes, "get_settings", lambda: Settings(_env_file=env))
        page = client.get("/ai").text
    assert dotenv_values(env) == {"JOOBLE_API_KEY": "jooble-secreto", "INFOJOBS_CLIENT_ID": "ij-id",
                                  "INFOJOBS_CLIENT_SECRET": "ij-secreto", "RAPIDAPI_KEY": "rapid-secreto"}
    assert "secreto" not in page and page.count("Guardad") >= 4


def test_pasting_waits_for_a_running_refresh() -> None:
    with TestClient(create_app(), base_url="http://127.0.0.1:8000") as client:
        client.headers["origin"] = "http://127.0.0.1:8000"
        job_id = _job_from("linkedin_email")
        assert routes.pipeline_lock.acquire(blocking=False)
        try:
            reply = client.post(f"/jobs/{job_id}/description", data={"description": "Nuevo"}, follow_redirects=False)
        finally:
            routes.pipeline_lock.release()
    assert reply.status_code == 303 and "err=" in reply.headers["location"]
    assert _stored(job_id) == ("Corta", "scored", 2)


def test_connections_page_says_wanted_tasks_are_sent() -> None:
    with TestClient(create_app(), base_url="http://127.0.0.1:8000") as client:
        assert client.get("/ai").text.count("herramientas que quieres hacer más") == 2


def test_an_old_score_does_not_return_after_pasting_valid_text() -> None:
    with TestClient(create_app(), base_url="http://127.0.0.1:8000") as client:
        client.headers["origin"] = "http://127.0.0.1:8000"
        _paste_prefs()
        job_id = _job_from("adzuna", tag="stale")
        with get_session_factory()() as db:
            db.get(Job, job_id).score_hash = "antiguo"
            db.commit()
        client.post(f"/jobs/{job_id}/description", data={"description": "Puesto con turno partido."})
        with get_session_factory()() as db:
            for extra, expected in (("dealbreakers: [turno partido]\n", "filtered_out"), ("", "pending_score")):
                _paste_prefs(extra)
                run_prefilter(db, load_preferences(), recheck_existing=True)
                assert db.get(Job, job_id).scoring_status == expected


@pytest.mark.parametrize("follow_up", ["none", "kanban", "notes", "doc"])
def test_pasted_dealbreaker_is_rejected_without_changes_and_can_be_corrected(follow_up: str) -> None:
    with TestClient(create_app(), base_url="http://127.0.0.1:8000") as client:
        client.headers["origin"] = "http://127.0.0.1:8000"
        _paste_prefs("dealbreakers: [turno de noche]\n")
        job_id = _job_from("adzuna", tag=f"rejected-{follow_up}")
        with get_session_factory()() as db:
            job = db.get(Job, job_id)
            job.score_hash = "antiguo"
            if follow_up == "kanban":
                job.kanban_status = "aplicada"
            elif follow_up == "notes":
                job.notes = "Llamar el lunes"
            elif follow_up == "doc":
                db.add(GeneratedDoc(job_id=job_id, doc_type="cover_letter", content_md="Carta", provider="compatible"))
            db.commit()

        def snapshot() -> dict:
            with get_session_factory()() as db:
                job = db.get(Job, job_id)
                columns = {column.name: getattr(job, column.name) for column in Job.__table__.columns}
                return columns | {"docs": len(job.generated_docs)}

        before = snapshot()
        reply = client.post(f"/jobs/{job_id}/description", data={"description": "Puesto con turno de noche."})
        assert "no cumple tus condiciones" in reply.text and "No se ha cambiado nada" in reply.text
        assert "noche" not in str(reply.url)  # el motivo lleva datos de las preferencias
        assert f'action="/jobs/{job_id}/description"' in reply.text
        assert snapshot() == before

        client.post(f"/jobs/{job_id}/description", data={"description": "Puesto con horario de mañana."})
        assert _stored(job_id) == ("Puesto con horario de mañana.", "pending_score", 0)


@pytest.mark.parametrize("text_value", ["Puesto con turno de noche.", "Puesto con horario de mañana."])
def test_pasting_keeps_an_application_marked_meanwhile(text_value: str, monkeypatch) -> None:
    with TestClient(create_app(), base_url="http://127.0.0.1:8000") as client:
        client.headers["origin"] = "http://127.0.0.1:8000"
        _paste_prefs("dealbreakers: [turno de noche]\n")
        job_id = _job_from("adzuna", tag=f"marked-{len(text_value)}")
        evaluate = routes.evaluate_prefilter

        def marks_as_applied_meanwhile(job, prefs):
            client.post(f"/jobs/{job_id}/kanban", data={"kanban_status": "aplicada"})
            return evaluate(job, prefs)

        monkeypatch.setattr(routes, "evaluate_prefilter", marks_as_applied_meanwhile)
        client.post(f"/jobs/{job_id}/description", data={"description": text_value})
    with get_session_factory()() as db:
        job = db.get(Job, job_id)
        assert job.kanban_status == "aplicada" and job.scoring_status != "filtered_out"


def test_refresh_names_partial_sources_without_their_queries(monkeypatch) -> None:
    partial = SourceRun(source_name="ecyl", status="ok", inserted_count=1,
                        error_message="Errores parciales: ecyl:puesto-privado (TypeError: x)")
    monkeypatch.setattr("jobradar.web.refresh_manager.run_ingestion", lambda db, on_progress=None: [partial])
    monkeypatch.setattr("jobradar.web.refresh_manager.run_prefilter_if_needed", lambda db, prefs: (0, 0))
    with TestClient(create_app(), base_url="http://127.0.0.1:8000") as client:
        manager = RefreshManager()
        manager._run_worker()
        message = manager.get_state().message
        assert "Resultados parciales en 1 fuente(s): Castilla y León (ECyL)" in message
        assert "puesto-privado" not in message
        with get_session_factory()() as db:
            db.add(SourceRun(source_name="ecyl", status="ok", inserted_count=1, error_message=partial.error_message,
                             started_at=datetime.now(UTC) + timedelta(minutes=1)))
            db.commit()
        page = client.get("/").text
    assert "resultados parciales" in page and "puesto-privado" not in page
