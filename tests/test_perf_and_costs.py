"""Tests TDD de rendimiento, complejidad Big-O, índices SQL y ahorro de tokens LLM (bloque 2)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

from sqlalchemy import text

from jobradar.db import get_engine, get_session_factory, init_db
from jobradar.models import Job
from jobradar.profile.builder import ProfileSummary
from jobradar.profile.preferences import Preferences
from jobradar.scoring.prompts import build_batch_scoring_messages, clip_job_description
from jobradar.scoring.providers.gemini_api import GeminiApiProvider
from jobradar.sources.remoteok import RemoteOKSource


def test_gemini_scoring_sets_thinking_budget_zero_8192_tokens_and_counts_thoughts() -> None:
    captured: dict = {}
    sample = json.dumps(
        [
            {
                "job_id": 1,
                "score_total": 80,
                "subpuntuaciones": {
                    "encaje_tecnico": 80,
                    "codigo_agentes": 80,
                    "salario_vs_actual": 80,
                    "remoto_flexibilidad": 80,
                    "crecimiento_producto": 80,
                },
                "razones": ["OK"],
                "riesgos": [],
                "skills_que_faltan": [],
                "veredicto": "aplicar",
                "comparacion_actual": "Mejor.",
            }
        ]
    )

    class _CapturingClient:
        class models:
            @staticmethod
            def generate_content(model, contents, config=None):
                captured["config"] = config
                usage = SimpleNamespace(
                    prompt_token_count=1000,
                    candidates_token_count=200,
                    thoughts_token_count=150,
                )
                return SimpleNamespace(text=sample, usage_metadata=usage)

    gemini = GeminiApiProvider(api_key="fake", model="gemini-2.5-flash", client=_CapturingClient())
    gemini.score_batch("jobs json", system_instruction="SYS")
    assert captured["config"]["max_output_tokens"] == 12288
    assert captured["config"]["thinking_config"] == {"thinking_budget": 0}
    assert gemini.last_usage == (1000, 350)


def test_scoring_prompt_moves_profile_to_system_instruction_and_omits_null_salaries() -> None:
    summary = ProfileSummary(
        profile_hash="h_cache",
        seniority="Mid",
        skills=["Python"],
        sanitized_context="PROFILE_PREFIX_CACHE_MARKER",
    )
    job = Job(
        id=5,
        source="remotive",
        dedup_key="c|t|r",
        title="AI Engineer",
        company="CacheCo",
        location="Remote",
        description="A" * 5000,
        salary_min=None,
        salary_max=None,
    )
    sys_msg, user_msg = build_batch_scoring_messages([job], summary, Preferences())
    assert "PROFILE_PREFIX_CACHE_MARKER" in sys_msg
    assert "PROFILE_PREFIX_CACHE_MARKER" not in user_msg
    assert '"salary_min": null' not in user_msg
    assert '"salary_max": null' not in user_msg
    assert len(clip_job_description("B" * 5000)) <= 2425


def test_sqlite_indexes_exist_and_job_json_properties_cache_and_invalidate(tmp_path) -> None:
    db_url = f"sqlite:///{tmp_path / 'idx_cache.db'}"
    init_db(db_url)
    engine = get_engine(db_url)
    with engine.connect() as conn:
        indexes = {
            row[0]
            for row in conn.execute(
                text("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='jobs'")
            ).fetchall()
        }
    for col in ("posted_at", "fetched_at", "verdict", "notified_at"):
        assert any(col in idx for idx in indexes), f"Falta índice para jobs.{col} en {indexes}"
    engine.dispose()

    # Propiedades JSON cachean resultado e invalidan si cambia *_json
    job = Job(
        source="remotive",
        dedup_key="j|1|r",
        title="AI",
        company="C",
        skills_missing_json='["Docker", "Kubernetes"]',
    )
    first = job.skills_missing
    second = job.skills_missing
    assert first is second
    job.skills_missing_json = '["Rust"]'
    assert job.skills_missing == ["Rust"]


def test_run_prefilter_if_needed_skips_full_rescan_when_prefs_unchanged(tmp_path, monkeypatch) -> None:
    from jobradar.scoring import prefilter as pf_mod

    db_url = f"sqlite:///{tmp_path / 'pf_cache.db'}"
    init_db(db_url)
    factory = get_session_factory(db_url)

    recheck_flags: list[bool] = []
    orig = pf_mod.run_prefilter

    def _spy(db, prefs, recheck_existing=False):
        recheck_flags.append(recheck_existing)
        return orig(db, prefs, recheck_existing=recheck_existing)

    monkeypatch.setattr(pf_mod, "run_prefilter", _spy)
    prefs = Preferences()
    with factory() as db:
        pf_mod.run_prefilter_if_needed(db, prefs)
        pf_mod.run_prefilter_if_needed(db, prefs)
    assert recheck_flags == [True, False]
    get_engine(db_url).dispose()


def test_remoteok_stops_parsing_html_after_80_jobs(monkeypatch) -> None:
    fake_items = [
        {
            "id": str(i),
            "position": f"AI Engineer {i}",
            "company": f"Co {i}",
            "location": "Remote",
            "description": "<p>Python LLM</p>",
        }
        for i in range(250)
    ]
    fake_resp = MagicMock()
    fake_resp.json.return_value = fake_items
    fake_resp.raise_for_status.return_value = None
    monkeypatch.setattr("jobradar.sources.remoteok.httpx.get", lambda *a, **kw: fake_resp)

    clean_calls = 0

    def _counting_clean(html: str) -> str:
        nonlocal clean_calls
        clean_calls += 1
        return "Python LLM"

    monkeypatch.setattr("jobradar.sources.remoteok.clean_html", _counting_clean)
    jobs = RemoteOKSource().fetch()
    assert len(jobs) == 80
    assert clean_calls == 80
