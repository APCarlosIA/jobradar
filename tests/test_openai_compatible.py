"""API compatible con OpenAI y modelos locales, siempre con transporte simulado (sin red)."""

from __future__ import annotations

import json
import re

import httpx
import pytest

from jobradar.scoring.providers.base import (
    ProviderError,
    QuotaExhaustedError,
    call_generate_text,
    call_score_batch,
    extract_json_array,
)
from jobradar.scoring.providers.openai_compatible import OpenAICompatibleProvider

KEY = "sk-ficticia-123456"
REMOTE = "https://api.example.com/v1"
LOCAL = "http://127.0.0.1:11434/v1"


def _item(job_id: int = 1) -> dict:
    return {
        "job_id": job_id,
        "score_total": 80,
        "subpuntuaciones": {
            "encaje_tecnico": 80,
            "codigo_agentes": 80,
            "salario_vs_actual": 80,
            "remoto_flexibilidad": 80,
            "crecimiento_producto": 80,
        },
        "razones": ["Buen encaje"],
        "riesgos": [],
        "skills_que_faltan": ["Kubernetes"],
        "veredicto": "aplicar",
        "comparacion_actual": "Mejor que el puesto actual.",
    }


def _reply(content: object, **extra) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}], **extra})


def _provider(handler, base_url: str = REMOTE, api_key: str = KEY) -> OpenAICompatibleProvider:
    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)
    return OpenAICompatibleProvider(base_url, api_key, "modelo-x", client=client)


@pytest.mark.parametrize("base_url", [REMOTE, REMOTE + "/"])
def test_posts_messages_and_reads_text_and_tokens(base_url) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _reply("Hola", usage={"prompt_tokens": 12, "completion_tokens": 3})

    provider = _provider(handler, base_url)
    assert call_generate_text(provider, "USUARIO", system_instruction="SISTEMA") == "Hola"
    assert provider.name == "compatible"
    assert provider.last_usage == (12, 3)
    request = seen[0]
    assert (request.method, str(request.url)) == ("POST", f"{REMOTE}/chat/completions")
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert request.extensions["timeout"]["read"] == 120
    # Exacto: hay modelos que rechazan max_tokens o temperature
    assert json.loads(request.content) == {
        "model": "modelo-x",
        "messages": [{"role": "system", "content": "SISTEMA"}, {"role": "user", "content": "USUARIO"}],
    }


def test_scoring_separates_system_and_tolerates_missing_usage() -> None:
    bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return _reply(json.dumps([_item(7)]), usage=None)

    provider = _provider(handler)
    provider.last_usage = (9, 9)
    assert call_score_batch(provider, "OFERTAS", system_instruction="SISTEMA")[0].job_id == 7
    assert [m["role"] for m in bodies[0]["messages"]] == ["system", "user"]
    assert provider.last_usage == (0, 0)


def test_without_key_there_is_no_authorization_header() -> None:
    seen: list[httpx.Request] = []
    _provider(lambda r: seen.append(r) or _reply("ok"), LOCAL, api_key=" ").generate_text("p")
    assert "authorization" not in seen[0].headers
    assert seen[0].extensions["timeout"]["read"] == 600


@pytest.mark.parametrize("status", [301, 307, 400, 401, 403, 404, 429, 500])
def test_http_errors_are_readable_and_leak_nothing(status) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        body = f"clave {KEY} CUERPO {request.content.decode()}"
        return httpx.Response(status, text=body, headers={"Location": "https://otro.example.com/"})

    with pytest.raises(ProviderError) as info:
        _provider(handler).generate_text("PROMPT-PRIVADO")
    assert isinstance(info.value, QuotaExhaustedError) == (status == 429)
    assert calls == 1  # ni redirección ni reintento
    for private in (KEY, "CUERPO", "PROMPT-PRIVADO", "otro.example.com"):
        assert private not in str(info.value)


@pytest.mark.parametrize("exc_type", [httpx.ConnectError, httpx.ReadTimeout, httpx.LocalProtocolError])
def test_network_errors_do_not_include_the_key(exc_type) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise exc_type(f"Illegal header value b'Bearer {KEY}'")

    with pytest.raises(ProviderError) as info:
        _provider(handler).generate_text("p")
    assert KEY not in str(info.value)
    assert info.value.__suppress_context__  # tampoco en un traceback


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text="<html>no es json</html>"),
        httpx.Response(200, json=[]),
        httpx.Response(200, json={"error": {"message": KEY}}),
        httpx.Response(200, json={"choices": []}),
        httpx.Response(200, json={"choices": [{"message": None}]}),
        _reply(None),
        _reply("  "),
        _reply("<think>razonamiento sin terminar"),
        httpx.Response(200, json={"choices": [{"finish_reason": "length", "message": {"content": "# Carta a med"}}]}),
    ],
)
def test_unexpected_or_incomplete_responses_are_provider_errors(response) -> None:
    with pytest.raises(ProviderError) as info:
        _provider(lambda _r: response).generate_text("p")
    assert KEY not in str(info.value)


@pytest.mark.parametrize("key", ["clave-ñ-privada", "clave\nprivada"])
def test_key_that_cannot_travel_in_a_header_is_rejected_without_showing_it(key) -> None:
    with pytest.raises(ProviderError) as info:
        OpenAICompatibleProvider(REMOTE, key, "m")
    assert "privada" not in str(info.value)


@pytest.mark.parametrize(
    ("url", "is_local"),
    [
        ("http://localhost:1234/v1", True),
        ("http://LOCALHOST:1234/v1", True),
        ("http://127.0.0.1:11434/v1", True),
        ("http://127.8.8.8/v1", True),
        ("http://[::1]:11434/v1", True),
        ("https://api.example.com/v1", False),
        ("https://localhost.evil.com/v1", False),
        ("https://127.0.0.1.evil.com/v1", False),
    ],
)
def test_loopback_is_decided_by_host(url, is_local) -> None:
    provider = OpenAICompatibleProvider(url, "", "m")
    assert provider.is_local is is_local
    assert provider.batch_size == (3 if is_local else 25)
    assert provider._get_client().trust_env is not is_local


@pytest.mark.parametrize(
    "url",
    [
        "",
        "api.example.com/v1",
        "ftp://127.0.0.1/v1",
        "http://api.example.com/v1",
        "http://192.168.1.20:11434/v1",
        "http://localhost.evil.com/v1",
        "http://127.0.0.1.evil.com/v1",
        "http://127.0.0.1@evil.com/v1",
        "https://usuario:secreta@api.example.com/v1",
        "https://api.example.com/v1?api_key=secreta",
        "https://api.example.com:puerto-secreta/v1",
        "https://xn--a/v1",
        "https://api.example.com/v1?",
        "https://api.example.com/v1#",
    ],
)
def test_unsafe_or_invalid_base_urls_are_rejected(url) -> None:
    with pytest.raises(ProviderError) as info:
        OpenAICompatibleProvider(url, KEY, "m")
    assert "secreta" not in str(info.value) and KEY not in str(info.value)


def test_model_is_required() -> None:
    with pytest.raises(ProviderError, match="LLM_MODEL"):
        OpenAICompatibleProvider(REMOTE, KEY, " ")


def test_unusable_system_proxy_is_a_provider_error(monkeypatch) -> None:
    monkeypatch.setenv("ALL_PROXY", "nada://usuario:secreta@proxy.example.com")
    with pytest.raises(ProviderError) as info:
        OpenAICompatibleProvider(REMOTE, KEY, "m").generate_text("p")
    assert "secreta" not in str(info.value)


def test_broken_system_certificates_are_a_provider_error(monkeypatch, tmp_path) -> None:
    broken = tmp_path / "roto.pem"
    broken.write_text("no es un certificado")
    for path in (tmp_path / "no-existe.pem", broken):
        monkeypatch.setenv("SSL_CERT_FILE", str(path))
        with pytest.raises(ProviderError, match="certificados"):
            OpenAICompatibleProvider(REMOTE, KEY, "m").generate_text("p")


@pytest.mark.parametrize("tokens", ["Infinity", "NaN", "-5", "1" + "0" * 30, '"muchos"'])
def test_absurd_token_counts_are_ignored(tokens) -> None:
    body = '{"choices": [{"message": {"content": "Hola"}}], "usage": {"prompt_tokens": %s, "completion_tokens": 3}}'
    provider = _provider(lambda _r: httpx.Response(200, text=body % tokens))
    assert provider.generate_text("p") == "Hola"
    assert provider.last_usage == (0, 3)


_DEEP = "[" * 200_000 + "]" * 200_000


@pytest.mark.parametrize("body", [_DEEP, '{"choices": [{"message": {"content": "\\ud800"}}]}'])
def test_replies_that_python_cannot_handle_are_provider_errors(body) -> None:
    with pytest.raises(ProviderError):
        _provider(lambda _r: httpx.Response(200, text=body)).generate_text("p")


@pytest.mark.parametrize("raw", [_DEEP, "[" + "1" * 5000 + "]", '[{"job_id": Infinity}]'])
def test_scoring_content_that_python_cannot_handle_is_a_provider_error(raw) -> None:
    with pytest.raises(ProviderError):
        extract_json_array(raw)


def test_absurd_estimated_salary_is_dropped_because_sqlite_cannot_store_it() -> None:
    raw = json.dumps([_item() | {"salario_estimado_min": 30_000, "salario_estimado_max": 10**30}])
    result = extract_json_array(raw)[0]
    assert (result.salario_estimado_min, result.salario_estimado_max) == (30_000, None)


@pytest.mark.parametrize("raw", ["<think>\nplan [1]\n</think>\n# Carta", "plan sin apertura</think># Carta"])
def test_reasoning_blocks_never_reach_the_document(raw) -> None:
    assert _provider(lambda _r: _reply(raw)).generate_text("p") == "# Carta"


@pytest.mark.parametrize(
    "raw",
    [
        json.dumps([_item()]),
        f"```json\n{json.dumps([_item()])}\n```",
        json.dumps({"results": [_item()]}),
        json.dumps({"results": [_item()], "notas": ["una"]}),
        json.dumps({"notas": ["una"], "results": [_item()]}),
        f"```json\n{json.dumps({'results': [_item()], 'notas': []})}\n```",
        f"Aquí tienes:\n{json.dumps({'results': [_item()]})}\nEspero que ayude.",
        json.dumps(_item()),
        f"```\n{json.dumps(_item(), indent=2)}\n```",
        f"<think>miro [la oferta]</think>{json.dumps([_item()])}",
    ],
)
def test_scoring_accepts_how_small_models_wrap_json(raw) -> None:
    assert [r.job_id for r in _provider(lambda _r: _reply(raw), LOCAL).score_batch("p")] == [1]


def test_invalid_model_output_is_not_copied_to_errors_or_logs(caplog) -> None:
    bad = _item() | {"veredicto": "DATO-DEL-CV"}
    with pytest.raises(ProviderError) as info:
        extract_json_array(json.dumps([bad]))
    assert "veredicto" in str(info.value)
    assert "DATO-DEL-CV" not in str(info.value) + caplog.text


def _chat(request: httpx.Request) -> tuple[str, str]:
    system, user = json.loads(request.content)["messages"]
    return system["content"], user["content"]


def test_local_check_proves_the_start_of_a_long_prompt_arrives() -> None:
    codes: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        system, user = _chat(request)
        code = re.search(r"\b[0-9a-f]{8}\b", system[:80]).group()
        assert code not in system[80:] + user
        assert 28_000 <= len(system) <= 36_000  # unos 8.000 tokens en español
        codes.append(code)
        return _reply(f"El código es {code.upper()}.")

    provider = _provider(handler, LOCAL)
    provider.check_connection()
    provider.check_connection()
    assert codes[0] != codes[1]


def test_local_check_fails_mentioning_context_when_the_prompt_is_cut() -> None:
    with pytest.raises(ProviderError, match="contexto"):
        _provider(lambda _r: _reply("No veo ningún código."), LOCAL).check_connection()


@pytest.mark.parametrize("status", [400, 413])
def test_local_check_mentions_context_when_the_server_rejects_the_long_prompt(status) -> None:
    with pytest.raises(ProviderError, match="contexto"):
        _provider(lambda _r: httpx.Response(status, text="CUERPO"), LOCAL).check_connection()


def test_remote_check_is_a_short_call_and_reports_errors() -> None:
    seen: list[httpx.Request] = []
    _provider(lambda r: seen.append(r) or _reply("OK")).check_connection()
    assert len(seen) == 1 and len(seen[0].content) < 500
    with pytest.raises(ProviderError):
        _provider(lambda _r: httpx.Response(401)).check_connection()
