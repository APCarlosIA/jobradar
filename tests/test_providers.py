"""Tests TDD para los proveedores LLM (AgyCliProvider, GeminiApiProvider, GroqProvider)."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from jobradar.config import get_settings
from jobradar.db import get_engine, get_session_factory, init_db
from jobradar.models import Job, LlmUsage
from jobradar.profile.builder import ProfileSummary
from jobradar.profile.preferences import Preferences
from jobradar.scoring.providers import configured_providers, get_provider, is_default_configured
from jobradar.scoring.providers.agy_cli import AgyCliProvider
from jobradar.scoring.providers.base import ProviderError, QuotaExhaustedError
from jobradar.scoring.providers.gemini_api import GeminiApiProvider
from jobradar.scoring.providers.groq_api import GroqProvider
from jobradar.scoring.scorer import score_pending_jobs


def test_agy_cli_provider_parses_json_and_uses_exact_command(monkeypatch) -> None:
    captured_cmd: list[str] = []
    captured_kwargs: dict = {}
    payload = [
        {
            "job_id": 1,
            "score_total": 85,
            "subpuntuaciones": {
                "encaje_tecnico": 80,
                "codigo_agentes": 90,
                "salario_vs_actual": 80,
                "remoto_flexibilidad": 90,
                "crecimiento_producto": 85,
            },
            "razones": ["Buen encaje"],
            "riesgos": [],
            "skills_que_faltan": ["vLLM"],
            "veredicto": "aplicar",
            "comparacion_actual": "Mejor que el puesto actual.",
        }
    ]

    def fake_run(cmd, **kwargs):
        captured_cmd.extend(cmd)
        captured_kwargs.update(kwargs)
        # Simula envoltorio JSON de agy CLI con campo `result` o array directo
        return SimpleNamespace(returncode=0, stdout=json.dumps({"result": json.dumps(payload)}), stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    provider = AgyCliProvider(agy_bin="agy")
    results = provider.score_batch("prompt de prueba")

    assert captured_cmd == [
        "agy",
        "--output-format",
        "json",
        "--disable-slash-commands",
        "--model",
        "gemini-helium-medium",
    ]
    assert captured_kwargs.get("input") == "prompt de prueba"
    assert all("prompt de prueba" not in arg for arg in captured_cmd)
    assert len(results) == 1
    assert results[0].veredicto == "aplicar"


def test_agy_cli_provider_detects_quota_exhaustion_and_degrades_gracefully(tmp_path, monkeypatch) -> None:
    calls = 0

    def fake_run(cmd, **kwargs):
        nonlocal calls
        calls += 1
        return SimpleNamespace(
            returncode=1,
            stdout="",
            stderr="Error: Quota exhausted. Resets at 2026-12-20 04:00 UTC.",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)

    db_url = f"sqlite:///{tmp_path / 'agy_quota.db'}"
    init_db(db_url)
    factory = get_session_factory(db_url)

    with factory() as db:
        db.add(
            Job(
                source="remoteok",
                dedup_key="a|b|c",
                title="AI Engineer",
                company="A",
                location="Remote EU",
                remote_type="remote",
                description="Python LLM",
                scoring_status="pending_score",
            )
        )
        db.commit()

        provider = AgyCliProvider(agy_bin="agy")
        summary = ProfileSummary(profile_hash="h1", sanitized_context="Python")
        scored = score_pending_jobs(db, provider=provider, summary=summary, prefs=Preferences())

        job = db.query(Job).first()
        assert job is not None
        # Degradación elegante: queda pendiente de puntuar y sin reintentos agresivos
        assert job.scoring_status == "pending_score"
        assert scored == 0
        assert calls == 1

    get_engine(db_url).dispose()


def test_agy_cli_does_not_false_positive_on_quota_words_in_valid_response(monkeypatch) -> None:
    payload = [
        {
            "job_id": 2,
            "score_total": 75,
            "subpuntuaciones": {
                "encaje_tecnico": 75,
                "codigo_agentes": 80,
                "salario_vs_actual": 70,
                "remoto_flexibilidad": 80,
                "crecimiento_producto": 70,
            },
            "razones": ["Experiencia en rate limit y manejo de cuota de APIs"],
            "riesgos": [],
            "skills_que_faltan": [],
            "veredicto": "guardar",
            "comparacion_actual": "Buena mejora técnica.",
        }
    ]

    def fake_run(cmd, **kwargs):
        return SimpleNamespace(returncode=0, stdout=json.dumps({"result": json.dumps(payload)}), stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    provider = AgyCliProvider(agy_bin="agy")
    results = provider.score_batch("prompt")
    assert len(results) == 1
    assert results[0].job_id == 2


def test_agy_cli_provider_raises_quota_error_directly(monkeypatch) -> None:
    def fake_run(cmd, **kwargs):
        return SimpleNamespace(returncode=1, stdout="", stderr="Rate limit / quota reached. Try again in 3h.")

    monkeypatch.setattr(subprocess, "run", fake_run)
    provider = AgyCliProvider(agy_bin="agy")
    with pytest.raises(QuotaExhaustedError) as exc_info:
        provider.score_batch("prompt")
    assert "3h" in (exc_info.value.reset_info or "")


def test_gemini_and_groq_providers_parse_structured_output() -> None:
    sample = json.dumps(
        [
            {
                "job_id": 7,
                "score_total": 78,
                "subpuntuaciones": {
                    "encaje_tecnico": 75,
                    "codigo_agentes": 80,
                    "salario_vs_actual": 75,
                    "remoto_flexibilidad": 80,
                    "crecimiento_producto": 80,
                },
                "razones": ["Python real"],
                "riesgos": [],
                "skills_que_faltan": [],
                "veredicto": "guardar",
                "comparacion_actual": "Más código que tu puesto actual.",
            }
        ]
    )

    class FakeGeminiClient:
        class models:
            @staticmethod
            def generate_content(model, contents, config=None):
                return SimpleNamespace(text=sample)

    gemini = GeminiApiProvider(api_key="fake", client=FakeGeminiClient())
    assert gemini.score_batch("p")[0].job_id == 7

    class FakeGroqClient:
        class chat:
            class completions:
                @staticmethod
                def create(**kwargs):
                    msg = SimpleNamespace(content=sample)
                    return SimpleNamespace(choices=[SimpleNamespace(message=msg)])

    groq = GroqProvider(api_key="fake", client=FakeGroqClient())
    assert groq.score_batch("p")[0].job_id == 7


@pytest.mark.parametrize(
    ("model", "tuning"),
    [
        (None, {}),
        ("gemini-3.8-flash", {}),
        ("gemini-2.5-flash", {"temperature": 0.0, "thinking_config": {"thinking_budget": 0}}),
        ("gemini-2.5-flash-lite", {"temperature": 0.0, "thinking_config": {"thinking_budget": 0}}),
    ],
)
def test_gemini_uses_response_schema_and_only_the_parameters_of_its_family(model, tuning) -> None:
    captured: dict = {}
    sample = json.dumps(
        [
            {
                "job_id": 9,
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
                "comparacion_actual": "Mejor en todo que el actual.",
            }
        ]
    )

    class CapturingGeminiClient:
        class models:
            @staticmethod
            def generate_content(model, contents, config=None):
                captured["config"] = config
                return SimpleNamespace(text=sample)

    gemini = GeminiApiProvider(api_key="fake", client=CapturingGeminiClient(), **({"model": model} if model else {}))
    gemini.score_batch("prompt")
    assert captured["config"]["response_mime_type"] == "application/json"
    assert "response_schema" in captured["config"]
    sent = {key: captured["config"][key] for key in ("temperature", "top_p", "top_k", "thinking_config") if key in captured["config"]}
    assert sent == tuning
    gemini.generate_text("prompt")
    assert ("temperature" in captured["config"]) == bool(tuning) and "thinking_config" not in captured["config"]


def test_extract_json_array_preserves_valid_items_when_one_is_malformed() -> None:
    from jobradar.scoring.providers.base import extract_json_array

    payload = json.dumps(
        [
            {
                "job_id": 1,
                "score_total": 85,
                "subpuntuaciones": {
                    "encaje_tecnico": 85,
                    "codigo_agentes": 85,
                    "salario_vs_actual": 85,
                    "remoto_flexibilidad": 85,
                    "crecimiento_producto": 85,
                },
                "razones": ["Buen encaje"],
                "riesgos": [],
                "skills_que_faltan": [],
                "veredicto": "aplicar",
                "comparacion_actual": "Mejor que el puesto actual.",
            },
            {
                "job_id": 2,
                "score_total": 999,  # inválido (>100)
                "veredicto": "invalido",
            },
        ]
    )
    results = extract_json_array(payload)
    assert len(results) == 1
    assert results[0].job_id == 1


def test_gemini_sends_system_instruction_max_output_tokens_and_tracks_usage() -> None:
    captured: dict = {}
    sample = json.dumps(
        [
            {
                "job_id": 11,
                "score_total": 82,
                "subpuntuaciones": {
                    "encaje_tecnico": 80,
                    "codigo_agentes": 85,
                    "salario_vs_actual": 80,
                    "remoto_flexibilidad": 85,
                    "crecimiento_producto": 80,
                },
                "razones": ["OK"],
                "riesgos": [],
                "skills_que_faltan": [],
                "veredicto": "aplicar",
                "comparacion_actual": "Mejor que el actual.",
            }
        ]
    )

    class CapturingGeminiClient:
        class models:
            @staticmethod
            def generate_content(model, contents, config=None):
                captured["contents"] = contents
                captured["config"] = config
                usage = SimpleNamespace(prompt_token_count=1234, candidates_token_count=321)
                return SimpleNamespace(text=sample, usage_metadata=usage)

    gemini = GeminiApiProvider(api_key="fake", client=CapturingGeminiClient())
    gemini.score_batch("user payload", system_instruction="SYS_RULES")
    assert captured["config"]["system_instruction"] == "SYS_RULES"
    assert captured["config"]["max_output_tokens"] == 12288
    assert gemini.last_usage == (1234, 321)

    gemini.generate_text("gen payload", system_instruction="GEN_RULES")
    assert captured["config"]["system_instruction"] == "GEN_RULES"
    assert captured["config"]["max_output_tokens"] == 4096


def test_groq_sends_system_message_max_tokens_and_tracks_usage() -> None:
    captured: dict = {}

    class CapturingGroqClient:
        class chat:
            class completions:
                @staticmethod
                def create(**kwargs):
                    captured.update(kwargs)
                    msg = SimpleNamespace(content="# Carta generada")
                    usage = SimpleNamespace(prompt_tokens=800, completion_tokens=210)
                    return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=usage)

    groq = GroqProvider(api_key="fake", client=CapturingGroqClient())
    out = groq.generate_text("user payload", system_instruction="SYS_GROQ")
    assert out == "# Carta generada"
    assert captured["messages"][0] == {"role": "system", "content": "SYS_GROQ"}
    assert captured["messages"][1] == {"role": "user", "content": "user payload"}
    assert captured["max_tokens"] == 4096
    assert captured["model"] == "openai/gpt-oss-120b" and captured["reasoning_effort"] == "low"
    assert groq.last_usage == (800, 210)

    # Otras familias de Groq rechazan reasoning_effort: con un modelo antiguo o distinto no se envía
    captured.clear()
    GroqProvider(api_key="fake", model="llama-3.1-8b-instant", client=CapturingGroqClient()).generate_text("p")
    assert "reasoning_effort" not in captured


def test_agy_cli_combines_system_instruction_with_user_prompt(monkeypatch) -> None:
    captured_cmd: list[str] = []
    captured_input: dict[str, str] = {}

    def fake_run(cmd, **kwargs):
        captured_cmd.extend(cmd)
        captured_input["value"] = kwargs.get("input", "")
        return SimpleNamespace(returncode=0, stdout=json.dumps({"result": "ok"}), stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    provider = AgyCliProvider(agy_bin="agy")
    provider.generate_text("USER_BODY", system_instruction="SYSTEM_GUARD")
    assert "SYSTEM_GUARD" in captured_input["value"]
    assert "USER_BODY" in captured_input["value"]
    assert all("SYSTEM_GUARD" not in arg and "USER_BODY" not in arg for arg in captured_cmd)


def _configure(monkeypatch, **env: str) -> None:
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()


@pytest.mark.parametrize("name", ["desconocido", "gemini2", "sk-pegada-por-error"])
def test_unknown_provider_is_an_error_and_never_gemini(monkeypatch, name) -> None:
    _configure(monkeypatch, GEMINI_API_KEY="fake")
    with pytest.raises(ProviderError) as info:
        get_provider(name)
    assert name not in str(info.value)
    _configure(monkeypatch, DEFAULT_LLM_PROVIDER=name)
    with pytest.raises(ProviderError):
        get_provider("")
    assert not is_default_configured()


def test_blank_default_is_an_error_and_not_gemini(monkeypatch) -> None:
    _configure(monkeypatch, DEFAULT_LLM_PROVIDER=" ", GEMINI_API_KEY="fake")
    with pytest.raises(ProviderError):
        get_provider()
    assert not is_default_configured()


def test_empty_name_uses_the_configured_provider(monkeypatch) -> None:
    _configure(
        monkeypatch,
        DEFAULT_LLM_PROVIDER=" Compatible ",
        LLM_BASE_URL="http://localhost:1234/v1",
        LLM_MODEL="m",
        GEMINI_API_KEY="fake",
    )
    assert get_provider("").name == get_provider(None).name == "compatible"
    assert is_default_configured()
    assert configured_providers() == [("gemini", "Gemini"), ("compatible", "Modelo local")]


def test_configured_providers_lists_only_what_is_ready(monkeypatch, tmp_path) -> None:
    get_settings.cache_clear()
    assert configured_providers() == [] and not is_default_configured()

    _configure(monkeypatch, LLM_BASE_URL="http://api.example.com/v1", LLM_MODEL="m")  # http remoto: no vale
    assert configured_providers() == []

    agy = tmp_path / "agy"
    agy.write_text("#!/bin/sh\n")
    agy.chmod(0o755)
    _configure(monkeypatch, AGY_BIN=str(agy), LLM_BASE_URL="https://api.example.com/v1", GROQ_API_KEY="fake")
    assert configured_providers() == [("groq", "Groq"), ("agy", "Agy"), ("compatible", "Otra API")]
    assert not is_default_configured()  # el elegido es Gemini, sin clave
    _configure(monkeypatch, DEFAULT_LLM_PROVIDER="agy")
    assert is_default_configured()
    _configure(monkeypatch, AGY_BIN="agy-no-instalado")
    assert not is_default_configured()


def _failing_gemini(exc: Exception) -> GeminiApiProvider:
    def generate_content(**_kwargs):
        raise exc

    return GeminiApiProvider(api_key="clave-ficticia", client=SimpleNamespace(models=SimpleNamespace(generate_content=generate_content)))


def _failing_groq(exc: Exception) -> GroqProvider:
    def create(**_kwargs):
        raise exc

    completions = SimpleNamespace(create=create)
    return GroqProvider(api_key="clave-ficticia", client=SimpleNamespace(chat=SimpleNamespace(completions=completions)))


@pytest.mark.parametrize("build", [_failing_gemini, _failing_groq])
@pytest.mark.parametrize("text", ["clave-ficticia no válida", "429 quota clave-ficticia"])
def test_sdk_errors_do_not_show_the_key(monkeypatch, build, text) -> None:
    monkeypatch.setattr("jobradar.scoring.providers.gemini_api.time.sleep", lambda _s: None)
    exc = RuntimeError(text)
    exc.status_code = 418
    with pytest.raises(ProviderError) as info:
        build(exc).check_connection()
    assert "clave-ficticia" not in str(info.value) and "418" in str(info.value)


@pytest.mark.parametrize("build", [_failing_gemini, _failing_groq])
@pytest.mark.parametrize(
    ("code", "text", "is_quota"),
    [
        (429, "Too Many Requests", True),
        (400, "failed to generate JSON: quota 429 rate", False),
        (500, "could not generate", False),
        (None, "rate 429", False),
    ],
)
def test_quota_is_detected_by_status_code_and_not_by_words(monkeypatch, build, code, text, is_quota) -> None:
    monkeypatch.setattr("jobradar.scoring.providers.gemini_api.time.sleep", lambda _s: None)
    exc = RuntimeError(text)
    exc.code = code  # google-genai usa `code` y groq `status_code`
    with pytest.raises(ProviderError) as info:
        build(exc).generate_text("p")
    assert isinstance(info.value, QuotaExhaustedError) == is_quota


def test_groq_request_over_the_plan_limit_stops_without_spending_attempts() -> None:
    exc = RuntimeError("Request too large: tokens per minute")
    exc.status_code = 413
    with pytest.raises(QuotaExhaustedError, match="demasiado grande.*413"):
        _failing_groq(exc).generate_text("p")


def test_groq_scores_in_small_batches_within_free_plan_limit() -> None:
    captured: dict = {}
    sample = json.dumps([
        {
            "job_id": 7,
            "score_total": 80,
            "subpuntuaciones": {
                "encaje_tecnico": 80,
                "codigo_agentes": 80,
                "salario_vs_actual": 80,
                "remoto_flexibilidad": 80,
                "crecimiento_producto": 80,
            },
            "razones": ["ok"],
            "riesgos": [],
            "skills_que_faltan": [],
            "veredicto": "aplicar",
            "comparacion_actual": "Mejor.",
        }
    ])

    def create(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=sample))])

    groq = GroqProvider(api_key="fake", client=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))))
    assert groq.batch_size == 3
    assert groq.score_batch("p")[0].job_id == 7
    assert captured["max_tokens"] == 2048


def test_groq_cut_reply_only_discards_the_offer_that_does_not_fit(tmp_path) -> None:
    sub = dict.fromkeys(["encaje_tecnico", "codigo_agentes", "salario_vs_actual", "remoto_flexibilidad", "crecimiento_producto"], 80)

    def create(*, messages, **_):
        ids = [int(i) for i in re.findall(r'"job_id": (\d+)', messages[-1]["content"])]
        items = [
            {"job_id": i, "score_total": 80, "subpuntuaciones": sub, "veredicto": "aplicar", "comparacion_actual": "Mejor."} for i in ids
        ]
        text, reason = (json.dumps(items)[:40], "length") if 1 in ids else (json.dumps(items), "stop")
        return SimpleNamespace(choices=[SimpleNamespace(finish_reason=reason, message=SimpleNamespace(content=text))])

    groq = GroqProvider(api_key="fake", client=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))))
    db_url = f"sqlite:///{tmp_path / 'cut.db'}"
    init_db(db_url)
    with get_session_factory(db_url)() as db:
        db.add_all(
            Job(source="x", dedup_key=f"k{i}", title="Puesto", company=f"C{i}", description="d", scoring_status="pending_score")
            for i in range(8)
        )
        db.commit()
        assert score_pending_jobs(db, groq, ProfileSummary(profile_hash="h"), Preferences()) == 0
        assert "cortada" in db.query(LlmUsage).one().last_error
        for _ in range(5):
            score_pending_jobs(db, groq, ProfileSummary(profile_hash="h"), Preferences(), max_batches=1)
        states = {job.id: job.scoring_status for job in db.query(Job)}
        assert states == {1: "pending_score", **dict.fromkeys(range(2, 9), "scored")}
        score_pending_jobs(db, groq, ProfileSummary(profile_hash="h"), Preferences(), max_batches=1)
        assert db.get(Job, 1).scoring_status == "score_failed"


def test_check_connection_wraps_any_error_and_empty_reply(monkeypatch) -> None:
    provider = AgyCliProvider(agy_bin="agy")

    def fake_run(_cmd, **_kwargs):
        raise PermissionError("detalle interno")

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(ProviderError) as info:
        provider.check_connection()
    assert "detalle interno" not in str(info.value)

    out = SimpleNamespace(returncode=0, stdout=json.dumps({"result": ""}), stderr="")
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_kw: out)
    with pytest.raises(ProviderError):
        provider.check_connection()
    out.stdout = json.dumps({"result": "OK"})
    provider.check_connection()


def test_agy_failure_shows_only_the_code_and_what_to_do(monkeypatch) -> None:
    out = SimpleNamespace(returncode=7, stdout="PROMPT-PRIVADO", stderr="fallo con PROMPT-PRIVADO")
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_kw: out)
    with pytest.raises(ProviderError, match="código 7.*terminal") as info:
        AgyCliProvider(agy_bin="agy").generate_text("p")
    assert "PRIVADO" not in str(info.value)


def test_agy_usage_help_is_not_reported_as_exhausted_quota(monkeypatch) -> None:
    help_text = "flag needs an argument: -p\nUsage of agy:\n  usage           Show account quota usage"
    out = SimpleNamespace(returncode=2, stdout="", stderr=help_text)
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_kw: out)
    with pytest.raises(ProviderError, match="código 2") as info:
        AgyCliProvider(agy_bin="agy").generate_text("p")
    assert not isinstance(info.value, QuotaExhaustedError)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Resets at 2026-12-20 04:00 UTC.", "2026-12-20 04:00 UTC"),
        ("Resets at 2026-12-20T04:00:00Z", "2026-12-20T04:00:00Z"),
        ("Resets at 3pm", "3pm"),
        ("Try again in 2h 15m", "2h 15m"),
        ("Try again in 45 minutes", "45 minutes"),
        ("Try again in 3h Persona Ficticia", "3h"),
        ("Try again in Persona Ficticia", None),
        ("Resets at calle Mayor 3", None),
    ],
)
def test_agy_reset_info_is_only_a_time_or_duration(monkeypatch, text, expected) -> None:
    out = SimpleNamespace(returncode=1, stdout="", stderr=f"Quota exhausted. {text}")
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_kw: out)
    with pytest.raises(QuotaExhaustedError) as info:
        AgyCliProvider(agy_bin="agy").generate_text("p")
    assert info.value.reset_info == expected


def test_agy_runs_in_an_empty_temporary_folder(monkeypatch, tmp_path) -> None:
    (tmp_path / ".env").write_text("GEMINI_API_KEY=ficticia\n")
    script = tmp_path / "agy"
    script.write_text('#!/bin/sh\ncat >/dev/null\nprintf \'{"result": "%s|%s"}\' "$PWD" "$(ls -A | wc -l | tr -d " ")"\n')
    script.chmod(0o755)
    monkeypatch.chdir(tmp_path)
    folder, files = AgyCliProvider(agy_bin="./agy").generate_text("p").split("|")  # ruta relativa: también vale
    assert Path(folder).resolve() != tmp_path.resolve() and files == "0"
    assert not Path(folder).exists()
