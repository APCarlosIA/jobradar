"""Primer arranque: perfil con PDF, conexión de la IA y claves en `.env`."""

from __future__ import annotations

import io
import os
import stat
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

import jobradar.db as db_mod
from jobradar import __main__ as cli
from jobradar.config import ENV_FILE, Settings, get_settings
from jobradar.models import Job, ProjectProposal
from jobradar.profile.preferences import load_preferences
from jobradar.scoring.providers import get_provider, is_default_configured
from jobradar.scoring.providers.base import LLMProvider, ProviderError
from jobradar.web import ai_settings, routes
from jobradar.web.ai_settings import save_ai_settings
from jobradar.web.app import create_app, mint_login_ticket

KEY = "zqx-ficticia-9876"
LOCAL = "http://127.0.0.1:11434/v1"
PROFILE = {"candidate_name": "Ana Prueba", "target_roles": "Enfermera, Nurse"}


def _pdf(text: str = "", pages: int = 1) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        page = writer.add_blank_page(300, 300)
        if text:
            font = DictionaryObject({
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            })
            page[NameObject("/Resources")] = DictionaryObject(
                {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
            )
            stream = DecodedStreamObject()
            stream.set_data(f"BT /F1 12 Tf 20 200 Td ({text}) Tj ET".encode("latin-1"))
            page[NameObject("/Contents")] = writer._add_object(stream)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


@pytest.fixture
def env_file(tmp_path) -> Path:
    return tmp_path / "datos" / ".env"


@pytest.fixture
def profile_dir(tmp_path, monkeypatch) -> Path:
    """Persona nueva: carpeta de perfil sin crear."""
    pdir = tmp_path / "perfil-nuevo"
    monkeypatch.setenv("PROFILE_DIR", str(pdir))
    get_settings.cache_clear()
    return pdir


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'web.db'}")
    get_settings.cache_clear()
    monkeypatch.setattr(db_mod, "_engine", None)
    monkeypatch.setattr(db_mod, "_SessionLocal", None)
    with TestClient(create_app()) as test_client:
        yield test_client


def _digest(html: str) -> str:
    return html.split('name="texts_digest" value="')[1].split('"')[0]


def _files(folder: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in folder.iterdir()} if folder.exists() else {}


# --- save_ai_settings ---------------------------------------------------------------


def test_save_keeps_comments_and_other_keys_with_private_mode(env_file) -> None:
    env_file.parent.mkdir()
    original = "# Mis notas\nIMAP_USER=ana  # correo\nGEMINI_MODEL=uno # fijo\n\nexport OTRA='x y'\nGEMINI_API_KEY=vieja"
    env_file.write_text(original)
    env_file.chmod(0o644)
    save_ai_settings({"GEMINI_API_KEY": KEY, "GEMINI_MODEL": "uno", "GROQ_MODEL": "g"}, env_file)
    assert env_file.read_text() == original.replace("GEMINI_API_KEY=vieja", f"GEMINI_API_KEY='{KEY}'\nGROQ_MODEL='g'\n")
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600
    assert list(_files(env_file.parent)) == [".env"]


def test_save_creates_private_folder_and_file(env_file) -> None:
    save_ai_settings({"GEMINI_API_KEY": KEY}, env_file)
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600
    assert stat.S_IMODE(env_file.parent.stat().st_mode) == 0o700
    assert Settings(_env_file=env_file).gemini_api_key == KEY


@pytest.mark.parametrize(
    "value",
    ["a#b", "a #b", "#a", "'a'", '"a"', "a'b\"c", "a\\", "\\'", "a\\\\nb", " a b ", "$A", "${", "${HOME}", "$${HOME}",
     "${HOME:-x}", "${${HOME}}", "${:-$}{A}", "a}${", "="],
)
def test_round_trip_is_exact_through_settings(env_file, value) -> None:
    save_ai_settings({"GEMINI_API_KEY": value, "GROQ_API_KEY": value}, env_file)
    saved = Settings(_env_file=env_file)
    assert (saved.gemini_api_key, saved.groq_api_key) == (value, value)


def test_existing_expansion_keeps_working(env_file) -> None:
    env_file.parent.mkdir()
    env_file.write_text("MI_CLAVE=abc\nGROQ_API_KEY=${MI_CLAVE}\n")
    save_ai_settings({"GEMINI_API_KEY": "${MI_CLAVE}"}, env_file)
    saved = Settings(_env_file=env_file)
    assert (saved.groq_api_key, saved.gemini_api_key) == ("abc", "${MI_CLAVE}")


@pytest.mark.parametrize(
    "values",
    [
        {"GEMINI_API_KEY": "a\nPORT=1"},
        {"GEMINI_API_KEY": "a\rb"},
        {"GEMINI_API_KEY": "a\x00b"},
        {"GEMINI_API_KEY": "a\u2028b"},
        {"GEMINI_API_KEY": "clavé"},
        {"DEFAULT_LLM_PROVIDER": "desconocido"},
        {"AGY_BIN": "/bin/sh"},
        {"APP_AUTH_TOKEN": "x"},
        {"LLM_BASE_URL": "http://api.example.com/v1", "LLM_MODEL": "m"},
        {"LLM_BASE_URL": f"https://u:{KEY}@example.com/v1", "LLM_MODEL": "m"},
        {"LLM_BASE_URL": "https://example.com/v1", "LLM_MODEL": ""},
    ],
)
def test_rejected_values_leave_the_file_untouched(env_file, values) -> None:
    env_file.parent.mkdir()
    env_file.write_bytes(b"# nota\r\nGROQ_API_KEY=x\r\n")
    with pytest.raises(ProviderError) as info:
        save_ai_settings(values, env_file)
    assert KEY not in str(info.value)
    assert _files(env_file.parent) == {".env": b"# nota\r\nGROQ_API_KEY=x\r\n"}


def test_failed_write_leaves_file_and_no_copy(env_file, monkeypatch) -> None:
    env_file.parent.mkdir()
    env_file.write_text("GEMINI_API_KEY=vieja\n")
    modes: list[int] = []

    def fail(src, _dst) -> None:
        modes.append(stat.S_IMODE(os.stat(src).st_mode))
        raise PermissionError(KEY)

    monkeypatch.setattr(ai_settings.os, "replace", _only_final(fail, env_file))
    with pytest.raises(ProviderError) as info:
        save_ai_settings({"GEMINI_API_KEY": KEY}, env_file)
    assert modes == [0o600] and KEY not in str(info.value)
    assert _files(env_file.parent) == {".env": b"GEMINI_API_KEY=vieja\n"}


def _only_final(fail, target: Path):
    real = os.replace  # dotenv también usa `os.replace` sobre la copia
    return lambda src, dst: fail(src, dst) if Path(dst) == target.resolve() else real(src, dst)


def test_unreadable_or_invalid_env_is_a_clear_error(env_file) -> None:
    env_file.parent.mkdir()
    for content in (b"\xff\xfe\n", b"PORT=zqx-ficticia-9876\n"):
        env_file.write_bytes(content)
        with pytest.raises(ProviderError) as info:
            save_ai_settings({"GEMINI_API_KEY": "x"}, env_file)
        assert KEY not in str(info.value)
        assert _files(env_file.parent) == {".env": content}


def test_symlink_is_kept_and_its_target_updated(env_file, tmp_path) -> None:
    env_file.parent.mkdir()
    real = tmp_path / "secretos"
    real.write_text("# real\n")
    env_file.symlink_to(real)
    save_ai_settings({"GEMINI_API_KEY": KEY}, env_file)
    assert env_file.is_symlink() and real.read_text() == f"# real\nGEMINI_API_KEY='{KEY}'\n"


def test_lowercase_names_in_the_file_do_not_win(env_file) -> None:
    env_file.parent.mkdir()
    env_file.write_text("llm_base_url=https://a.example/v1\nllm_api_key=vieja\n")
    save_ai_settings({"LLM_BASE_URL": "https://b.example/v1", "LLM_MODEL": "m"}, env_file)
    assert "vieja" not in env_file.read_text()
    assert Settings(_env_file=env_file).llm_base_url == "https://b.example/v1"


@pytest.mark.parametrize(
    ("new_url", "kept"),
    [
        ("https://API.example.com:443/otra", True),
        ("https://otra.example.com/v1", False),
        ("https://api.example.com:8443/v1", False),
        ("http://127.0.0.1:11434/v1", False),
    ],
)
def test_key_only_survives_on_the_same_host(env_file, new_url, kept) -> None:
    first = {"DEFAULT_LLM_PROVIDER": "compatible", "LLM_BASE_URL": "https://api.example.com/v1", "LLM_MODEL": "m"}
    save_ai_settings({**first, "LLM_API_KEY": KEY}, env_file)
    save_ai_settings({**first, "LLM_BASE_URL": new_url}, env_file)
    assert Settings(_env_file=env_file).llm_api_key == (KEY if kept else "")
    assert (KEY in env_file.read_text()) is kept


def test_key_without_known_host_is_not_sent_to_a_new_one(env_file) -> None:
    env_file.parent.mkdir()
    env_file.write_text(f"LLM_API_KEY={KEY}\n")
    save_ai_settings({"LLM_BASE_URL": "https://b.example/v1", "LLM_MODEL": "m"}, env_file)
    assert KEY not in env_file.read_text()


@pytest.mark.parametrize("name", ["LLM_API_KEY", "llm_api_key"])
def test_exported_key_cannot_reach_a_new_host(env_file, monkeypatch, name) -> None:
    monkeypatch.setenv(name, KEY)
    with pytest.raises(ProviderError, match="LLM_API_KEY"):
        save_ai_settings({"LLM_BASE_URL": "https://b.example/v1", "LLM_MODEL": "m"}, env_file)
    assert not env_file.exists()


# --- /ai ----------------------------------------------------------------------------


def test_ai_page_says_there_is_a_key_without_showing_it(client) -> None:
    assert "Clave guardada" not in client.get("/ai").text
    ENV_FILE.write_text(f"GEMINI_API_KEY={KEY}\nLLM_BASE_URL=https://u:{KEY}@example.com/v1\nLLM_MODEL=m\nLLM_API_KEY={KEY}\n")
    get_settings.cache_clear()
    html = client.get("/ai").text
    assert "Clave guardada" in html and "Gemini" in html
    assert KEY not in html and KEY[:6] not in html and KEY[-4:] not in html


def test_ai_page_explains_where_the_profile_goes(client) -> None:
    html = client.get("/ai").text
    for text in ("no con la suscripción", "cloud", LOCAL, "http://127.0.0.1:1234/v1"):
        assert text in html
    assert "<script>" not in html and "style=" not in html and "onclick" not in html
    assert html.count('type="password"') == 8 and html.count('autocomplete="off"') == 10  # 4 de IA, Adzuna y las otras fuentes
    assert "Conectar una IA" in client.get("/").text


def test_saved_ai_is_used_without_restart(client) -> None:
    reply = client.post(
        "/ai", data={"option": "gemini", "api_key": f" {KEY}\n", "model": "gemini-x"}, follow_redirects=False
    )
    assert reply.status_code == 303 and reply.headers["location"].startswith("/ai?msg=")
    assert KEY not in reply.headers["location"]
    provider = get_provider("")
    assert (provider.name, provider.api_key, provider.model) == ("gemini", KEY, "gemini-x")

    # Clave en blanco: se conserva
    client.post("/ai", data={"option": "gemini", "api_key": "", "model": "gemini-y"})
    assert (get_provider("").api_key, get_provider("").model) == (KEY, "gemini-y")

    client.post("/ai", data={"option": "local", "base_url": LOCAL, "model": "qwen"})
    provider = get_provider("")
    assert provider.name == "compatible" and provider.is_local
    assert get_settings().gemini_api_key == KEY


def test_changing_host_removes_the_key_and_says_so(client) -> None:
    api = {"option": "api", "base_url": "https://api.example.com/v1", "model": "m"}
    client.post("/ai", data={**api, "api_key": KEY})
    same = client.post("/ai", data={**api, "model": "m2"})
    assert get_settings().llm_api_key == KEY and "se ha borrado" not in same.text
    moved = client.post("/ai", data={"option": "local", "base_url": LOCAL, "model": "qwen"})
    assert get_settings().llm_api_key == "" and "se ha borrado" in moved.text
    client.post("/ai", data={**api, "api_key": KEY})
    other = client.post("/ai", data={**api, "base_url": "https://otra.example.com/v1"})
    assert get_settings().llm_api_key == "" and "se ha borrado" in other.text
    assert 'id="ai-test"' in other.text  # el aviso pide pulsar ese botón


@pytest.mark.parametrize(
    "data",
    [
        {"option": "gemini", "model": "m"},  # sin clave
        {"option": "gemini", "model": "m", "api_key": f"{KEY}\nPORT=1"},
        {"option": "otra", "api_key": KEY},
        {"option": "agy", "model": "m"},  # sin instalar
        {"option": "api", "base_url": f"https://u:{KEY}@example.com/v1", "model": "m", "api_key": KEY},
        {"option": "api", "base_url": "http://example.com/v1", "model": "m", "api_key": KEY},
        {"option": "local", "base_url": "https://example.com/v1", "model": "m", "api_key": KEY},
    ],
)
def test_bad_ai_form_saves_nothing_and_does_not_return_the_key(client, data) -> None:
    ENV_FILE.write_text("# nota\n")
    reply = client.post("/ai", data=data, follow_redirects=False)
    assert reply.status_code == 400
    assert 'role="alert"' in reply.text and KEY not in reply.text
    assert ENV_FILE.read_text() == "# nota\n"


@pytest.mark.parametrize(
    "wrong",
    [
        {"base_url": KEY},
        {"base_url": f"https://example.com/{KEY}?x=1"},
        {"base_url": f"http://example.com/{KEY}"},
        {"base_url": "http://example.com/v1", "model": KEY},
    ],
)
def test_key_pasted_in_another_field_does_not_come_back(client, wrong) -> None:
    saved = {"option": "api", "base_url": "https://api.example.com/v1", "model": "mi-modelo"}
    client.post("/ai", data=saved)
    reply = client.post("/ai", data={**saved, **wrong}, follow_redirects=False)
    assert reply.status_code == 400 and KEY not in reply.text
    assert "Vuelve a escribir la dirección y el modelo" in reply.text
    assert 'value="https://api.example.com/v1"' in reply.text and 'value="mi-modelo"' in reply.text  # lo guardado


@pytest.mark.parametrize("fake", ["sk-ficticia-0123456789abcdef", "AIzaFicticia0123456789abcdef", "gsk_ficticia0123456789abcdef"])
@pytest.mark.parametrize("field", ["model", "base_url"])
def test_value_that_looks_like_a_key_is_not_saved_as_model_or_address(client, field, fake) -> None:
    data = {"option": "api", "base_url": "https://api.example.com/v1", "model": "m"}
    data[field] = fake if field == "model" else f"https://api.example.com/{fake}"
    reply = client.post("/ai", data=data, follow_redirects=False)
    assert reply.status_code == 400 and "parece una clave" in reply.text and fake not in reply.text
    assert not ENV_FILE.exists()


def test_saving_the_ai_during_a_run_says_the_run_keeps_the_previous_one(client) -> None:
    data = {"option": "local", "base_url": LOCAL, "model": "m"}
    assert "IA anterior" not in client.post("/ai", data=data).text
    with routes.pipeline_lock:
        assert "IA anterior" in client.post("/ai", data=data).text


def test_invalid_setting_error_names_the_real_file(client) -> None:
    ENV_FILE.write_text("PORT=no-es-un-numero\n")
    reply = client.post("/ai", data={"option": "gemini", "api_key": KEY, "model": "m"}, follow_redirects=False)
    assert reply.status_code == 400 and "no válidos en .env:" in reply.text and ".env." not in reply.text


def test_system_variables_are_announced_and_block_useless_saves(client, monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "")  # vacía, pero tapa el .env igual
    get_settings.cache_clear()
    assert "GEMINI_API_KEY" in client.get("/ai").text
    reply = client.post("/ai", data={"option": "gemini", "api_key": KEY, "model": "m"}, follow_redirects=False)
    assert reply.status_code == 400 and "GEMINI_API_KEY" in reply.text and KEY not in reply.text
    assert not ENV_FILE.exists()
    # Otra IA que no depende de esa variable se puede guardar
    ok = client.post("/ai", data={"option": "groq", "api_key": KEY, "model": "m"}, follow_redirects=False)
    assert ok.status_code == 303 and is_default_configured()


def _fake_check(monkeypatch, check) -> None:
    monkeypatch.setattr(LLMProvider, "check_connection", check)


def test_foreign_origin_cannot_save_or_test(client, monkeypatch) -> None:
    calls: list[int] = []
    _fake_check(monkeypatch, lambda _self: calls.append(1))
    ENV_FILE.write_text(f"GEMINI_API_KEY={KEY}\n")
    get_settings.cache_clear()
    form = {"option": "local", "base_url": LOCAL, "model": "m"}
    for headers in ({"origin": "https://evil.example"}, {"origin": "null"}, {"sec-fetch-site": "cross-site"}):
        for path in ("/ai", "/ai/test"):
            assert client.post(path, data=form, headers=headers, follow_redirects=False).status_code == 403
    assert calls == [] and ENV_FILE.read_text() == f"GEMINI_API_KEY={KEY}\n"


def test_connection_test_shows_success_or_the_error(client, monkeypatch) -> None:
    unset = client.post("/ai/test", headers={"HX-Request": "true"})
    assert unset.status_code == 200 and "GEMINI_API_KEY" in unset.text and "<html" not in unset.text

    client.post("/ai", data={"option": "gemini", "api_key": KEY, "model": "m"})
    used: list[str] = []
    _fake_check(monkeypatch, lambda self: used.append(self.api_key))
    # Prueba lo guardado: ignora lo que venga en el formulario
    ok = client.post("/ai/test", data={"api_key": "otra"}, headers={"HX-Request": "true"})
    assert "funciona" in ok.text and used == [KEY]
    assert "lo que está guardado" in client.get("/ai").text
    page = client.post("/ai/test")  # sin JavaScript
    assert "<html" in page.text and "funciona" in page.text

    def fail(_self) -> None:
        raise ProviderError("Cuota agotada de prueba.")

    _fake_check(monkeypatch, fail)
    assert "Cuota agotada de prueba." in client.post("/ai/test", headers={"HX-Request": "true"}).text


def test_slow_test_does_not_block_the_app_nor_run_twice(client, monkeypatch) -> None:
    client.post("/ai", data={"option": "local", "base_url": LOCAL, "model": "m"})
    started, release, calls = threading.Event(), threading.Event(), []

    def slow(_self) -> None:
        calls.append(1)
        started.set()
        release.wait(10)

    monkeypatch.setattr("jobradar.scoring.providers.OpenAICompatibleProvider.check_connection", slow)
    replies: list[str] = []
    worker = threading.Thread(target=lambda: replies.append(client.post("/ai/test").text))
    worker.start()
    try:
        assert started.wait(5)
        begin = time.monotonic()
        assert client.get("/").status_code == 200
        assert client.post("/manual", data={"title": "Enfermera", "company": "Clínica", "description": "x"}).status_code == 200
        assert "Ya hay una prueba en marcha" in client.post("/ai/test").text
        assert time.monotonic() - begin < 5 and calls == [1]
    finally:
        release.set()
        worker.join(5)
    assert "funciona" in replies[0]
    client.post("/ai/test")
    assert calls == [1, 1]  # el cerrojo se libera


# --- /profile -----------------------------------------------------------------------


def test_new_profile_form_has_no_example_values(client, profile_dir) -> None:
    html = client.get("/profile").text
    for name in ("candidate_name", "target_roles", "allowed_cities", "seniority"):
        tag = next(part for part in html.split("<input") if f'id="{name}"' in part).split(">")[0]
        assert 'value=""' in tag, name
    assert 'name="linkedin_file"' in html and "Guardar en PDF" in html


def test_copied_template_name_counts_as_empty(client, profile_dir) -> None:
    profile_dir.mkdir()
    (profile_dir / "preferences.yaml").write_text("anonymize: {candidate_name: Tu Nombre Completo}\n")
    assert "Tu Nombre Completo" not in client.get("/profile").text


@pytest.mark.parametrize("roles", ["", " , ", "—, ()"])
def test_profile_needs_a_role(client, profile_dir, roles) -> None:
    data = {**PROFILE, "target_roles": roles, "cv_text": "Texto que no quiero perder"}
    reply = client.post("/profile", data=data, follow_redirects=False)
    assert reply.status_code == 400 and 'id="target_roles-error"' in reply.text
    assert "Texto que no quiero perder" in reply.text and "Ana Prueba" in reply.text
    assert not profile_dir.exists()


def test_linkedin_pdf_becomes_text_and_wins_over_the_box(client, profile_dir) -> None:
    reply = client.post(
        "/profile",
        data={**PROFILE, "linkedin_text": "texto anterior"},
        files={"linkedin_file": ("Profile.pdf", _pdf("Enfermera en urgencias"), "application/pdf")},
        follow_redirects=False,
    )
    assert reply.status_code == 303
    assert (profile_dir / "linkedin.md").read_text() == "Enfermera en urgencias\n"


@pytest.mark.parametrize("field", ["cv_file", "linkedin_file"])
@pytest.mark.parametrize(
    ("name", "content", "words"),
    [
        ("x.pdf", _pdf(), "no tiene texto"),
        ("x.txt", b" \n", "no tiene texto"),
        ("x.pdf", b"no soy un pdf", "PDF"),
        ("x.pdf", b"%PDF-1.7\nroto", "dañado"),
        ("x.pdf", _pdf("hola", pages=31), "30 páginas"),
        ("x.pdf", b"%PDF-" + b"0" * (5 * 1024 * 1024), "5 MB"),
        ("x.docx", b"PK", ".pdf"),
    ],
)
def test_bad_file_writes_nothing(client, profile_dir, field, name, content, words) -> None:
    client.post("/profile", data={**PROFILE, "cv_text": "CV previo", "linkedin_text": "LinkedIn previo"})
    before = _files(profile_dir)
    other = "linkedin_file" if field == "cv_file" else "cv_file"
    files = {field: (name, content, "application/pdf"), other: ("ok.pdf", _pdf("bueno"), "application/pdf")}
    data = {"candidate_name": "Otra Persona", "target_roles": "Cocinera"}
    reply = client.post("/profile", data=data, files=files, follow_redirects=False)
    assert reply.status_code == 400
    error = reply.text.split(f'id="{field}-error"')[1].split("</strong>")[0]
    assert words in error
    assert "vuelve a elegir tus archivos" in reply.text  # el navegador los olvida, también el que estaba bien
    assert _files(profile_dir) == before


def test_first_profile_leads_to_the_ai_only_when_missing(client, profile_dir) -> None:
    first = client.post("/profile", data={**PROFILE, "cv_text": "CV"}, follow_redirects=False)
    assert first.status_code == 303 and first.headers["location"].startswith("/ai?msg=")
    assert load_preferences().target_roles == ["Enfermera", "Nurse"]
    again = client.post("/profile", data=PROFILE, follow_redirects=False)
    assert again.headers["location"].startswith("/profile?msg=")


def test_first_profile_with_ai_stays_in_profile(client, profile_dir) -> None:
    client.post("/ai", data={"option": "gemini", "api_key": KEY, "model": "m"})
    first = client.post("/profile", data={**PROFILE, "cv_text": "CV"}, follow_redirects=False)
    assert first.headers["location"].startswith("/profile?msg=")


def test_two_saves_at_once_do_not_mix(client, profile_dir, monkeypatch) -> None:
    first_saved, real_save, replies = threading.Event(), routes.save_preferences, []

    def slow_first(prefs, pdir):
        real_save(prefs, pdir)
        if prefs.anonymize.candidate_name == "Ana Uno":
            first_saved.set()
            time.sleep(0.5)  # sin cerrojo, el segundo guardado entero cabe aquí

    monkeypatch.setattr(routes, "save_preferences", slow_first)

    def save(name: str) -> None:
        data = {**PROFILE, "candidate_name": name, "cv_text": f"CV de {name}", "linkedin_text": f"LinkedIn de {name}"}
        replies.append(client.post("/profile", data=data, follow_redirects=False).status_code)

    threads = [threading.Thread(target=save, args=(name,)) for name in ("Ana Uno", "Eva Dos")]
    threads[0].start()
    assert first_saved.wait(5)
    threads[1].start()
    for thread in threads:
        thread.join(10)
    assert replies == [303, 303]
    name = load_preferences().anonymize.candidate_name
    assert (profile_dir / "cv.md").read_text() == f"CV de {name}\n"
    assert (profile_dir / "linkedin.md").read_text() == f"LinkedIn de {name}\n"


def test_completing_a_project_waits_for_the_profile_save(client, profile_dir, monkeypatch) -> None:
    with db_mod.get_session_factory()() as db:
        proposal = ProjectProposal(title="Panel de turnos", summary="x")
        db.add(proposal)
        db.commit()
        url = f"/gaps/projects/{proposal.id}/status"
    called = threading.Event()
    monkeypatch.setattr(routes, "complete_project_proposal", lambda *_args: called.set() or 0)
    worker = threading.Thread(target=client.post, args=(url,), kwargs={"data": {"status": "completado"}})
    with routes._profile_lock:
        worker.start()
        assert not called.wait(0.5)
    worker.join(5)
    assert called.is_set()


def test_profile_form_shows_it_is_working(client) -> None:
    form = client.get("/profile").text.split('action="/profile"')[1].split(">")[0]
    assert 'data-loading-text="Guardando…"' in form


def test_cleared_fields_are_saved_empty(client, profile_dir) -> None:
    full = {
        "seniority": "Senior", "country": "Portugal", "allowed_cities": "Lisboa", "keep_city": "Lisboa",
        "keep_current_role": "Jefa de planta", "want_more": "Triaje", "want_less": "Turnos",
        "favorite_companies": "Clínica", "dealbreakers": "Noches", "current_gross_eur": "20000",
        "min_target_gross_eur": "25000", "three_year_goal_eur": "30000",
        "cv_text": "CV previo", "linkedin_text": "LinkedIn previo", "projects_text": "Proyecto previo",
    }
    client.post("/profile", data={**PROFILE, **full})
    assert load_preferences().locations.country == "Portugal"
    blank = {**PROFILE, **dict.fromkeys(full, ""), "texts_digest": _digest(client.get("/profile").text)}
    reply = client.post("/profile", data=blank, follow_redirects=False)
    assert reply.status_code == 303
    prefs = load_preferences()
    assert prefs.seniority == "Según la experiencia del CV"
    assert (prefs.locations.country, prefs.locations.allowed_cities) == ("", [])
    assert (prefs.anonymize.keep_city, prefs.anonymize.keep_current_role) == ("", "")
    assert (prefs.technologies.want_more, prefs.technologies.want_less) == ([], [])
    assert (prefs.favorite_companies, prefs.dealbreakers) == ([], [])
    assert set(prefs.salary.model_dump().values()) == {0}
    assert "previo" not in (profile_dir / "profile_summary.json").read_text()
    assert not any((profile_dir / name).exists() for name in ("cv.md", "linkedin.md", "projects.md"))


TEXTS = {"cv_text": "CV nuevo", "linkedin_text": "LinkedIn nuevo", "projects_text": "Proyecto nuevo"}


def test_missing_or_blank_boxes_without_digest_keep_the_files(client, profile_dir) -> None:
    client.post("/profile", data={**PROFILE, **TEXTS})
    names = ("cv.md", "linkedin.md", "projects.md")
    before = [(profile_dir / name).read_text() for name in names]
    for boxes in ({}, dict.fromkeys(TEXTS, "")):
        assert client.post("/profile", data={**PROFILE, **boxes}, follow_redirects=False).status_code == 303
        assert [(profile_dir / name).read_text() for name in names] == before


def test_old_tab_neither_deletes_nor_overwrites_and_can_retry(client, profile_dir) -> None:
    old = _digest(client.get("/profile").text)  # pestaña abierta antes de guardar los textos
    client.post("/profile", data={**PROFILE, **TEXTS})
    before = _files(profile_dir)
    data = {**PROFILE, "candidate_name": "Eva Prueba", "cv_text": "CV viejo", "linkedin_text": "", "projects_text": " "}
    reply = client.post("/profile", data={**data, "texts_digest": old}, follow_redirects=False)
    assert reply.status_code == 400 and "otra pestaña" in reply.text
    assert _files(profile_dir) == before
    # Lo escrito se conserva; las casillas vacías traen lo guardado
    boxes = [part.split(">", 1)[1].split("</textarea>")[0] for part in reply.text.split("<textarea")[1:]]
    assert [box.strip() for box in boxes] == ["CV viejo", "LinkedIn nuevo", "Proyecto nuevo"]

    fresh = _digest(reply.text)
    assert fresh != old
    retry = {**data, "linkedin_text": boxes[1], "projects_text": "", "texts_digest": fresh}
    assert client.post("/profile", data=retry, follow_redirects=False).status_code == 303
    assert (profile_dir / "cv.md").read_text() == "CV viejo\n"
    assert (profile_dir / "linkedin.md").read_text() == "LinkedIn nuevo\n"
    assert not (profile_dir / "projects.md").exists()


def _saved_now(html: str) -> dict[str, str]:
    """Bloques «Texto guardado ahora» por casilla, con el HTML tal cual."""
    return {part.split('"')[0]: part.split(">", 1)[1].split("</pre>")[0].strip() for part in html.split('<pre id="saved-')[1:]}


def test_untouched_old_box_shows_the_newer_saved_text_each_time(client, profile_dir) -> None:
    client.post("/profile", data={**PROFILE, **TEXTS})
    page = client.get("/profile").text
    assert _saved_now(page) == {}
    data = {**PROFILE, **TEXTS, "linkedin_text": "LinkedIn nuevo\r\n", "texts_digest": _digest(page)}
    projects = profile_dir / "projects.md"
    for newer in ("Proyecto nuevo\n\n### Panel <b>&", "Proyecto nuevo\n\n### Otro más"):  # dos cambios seguidos
        projects.write_text(newer + "\n")
        reply = client.post("/profile", data=data, follow_redirects=False)
        assert reply.status_code == 400 and projects.read_text() == newer + "\n"
        shown = newer.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        assert _saved_now(reply.text) == {"projects_text": shown}  # las casillas iguales no llevan bloque
        assert "Texto guardado ahora" in reply.text and "lo que escribiste" not in reply.text
        assert "PDF ha cambiado" not in reply.text
        data["texts_digest"] = _digest(reply.text)
    assert client.post("/profile", data=data, follow_redirects=False).status_code == 303
    assert projects.read_text() == "Proyecto nuevo\n"


def test_box_filled_after_a_mismatch_shows_the_newest_text(client, profile_dir) -> None:
    old = _digest(client.get("/profile").text)
    client.post("/profile", data={**PROFILE, **TEXTS})
    first = client.post("/profile", data={**PROFILE, "texts_digest": old})
    assert first.status_code == 400 and _saved_now(first.text) == {}  # las vacías ya traen lo guardado
    (profile_dir / "cv.md").write_text("CV aún más nuevo\n")
    second = client.post("/profile", data={**PROFILE, **TEXTS, "texts_digest": _digest(first.text)})
    assert second.status_code == 400 and _saved_now(second.text) == {"cv_text": "CV aún más nuevo"}


def test_old_tab_does_not_replace_a_newer_pdf_without_saying_so(client, profile_dir) -> None:
    for text in ("Triaje", "Quirófano"):  # PDF nuevo y PDF cambiado
        old = _digest(client.get("/profile").text)
        client.post("/profile", data=PROFILE, files={"cv_file": ("cv.pdf", _pdf(text), "application/pdf")})
        before = _files(profile_dir)
        data = {**PROFILE, "cv_text": "CV viejo", "texts_digest": old}
        reply = client.post("/profile", data=data, follow_redirects=False)
        assert reply.status_code == 400 and "PDF ha cambiado" in reply.text
        assert _files(profile_dir) == before
    retry = client.post("/profile", data={**data, "texts_digest": _digest(reply.text)}, follow_redirects=False)
    assert retry.status_code == 303 and not (profile_dir / "cv.pdf").exists()


def test_other_errors_keep_the_digest_that_was_sent(client, profile_dir) -> None:
    old = _digest(client.get("/profile").text)
    client.post("/profile", data={**PROFILE, **TEXTS})
    for wrong in ({"w_encaje_tecnico": "99"}, {"w_encaje_tecnico": "99", "cv_text": "x"}):
        reply = client.post("/profile", data={**PROFILE, **wrong, "texts_digest": old})
        assert reply.status_code == 400 and _digest(reply.text) == old
    current = _digest(client.get("/profile").text)
    reply = client.post("/profile", data={**PROFILE, "target_roles": "", "texts_digest": current})
    assert reply.status_code == 400 and _digest(reply.text) == current


def test_failed_write_keeps_the_previous_profile(client, profile_dir, monkeypatch) -> None:
    client.post("/profile", data={**PROFILE, **TEXTS})
    before = _files(profile_dir)
    real_write = Path.write_bytes

    def full_disk(path, content):
        if path.name.startswith("cv.pdf"):
            real_write(path, content[:10])
            raise OSError("disco lleno")
        return real_write(path, content)

    monkeypatch.setattr(Path, "write_bytes", full_disk)
    with pytest.raises(OSError, match="disco lleno"):
        client.post(
            "/profile",
            data={**PROFILE, "candidate_name": "Eva Prueba", "linkedin_text": "otro"},
            files={"cv_file": ("cv.pdf", _pdf("Triaje"), "application/pdf")},
        )
    assert _files(profile_dir) == before


def test_blank_cv_box_keeps_the_uploaded_pdf(client, profile_dir) -> None:
    client.post("/profile", data=PROFILE, files={"cv_file": ("cv.pdf", _pdf("Triaje"), "application/pdf")})
    client.post("/profile", data={**PROFILE, "cv_text": ""})
    assert "Triaje" in (profile_dir / "profile_summary.json").read_text()


@pytest.mark.parametrize("name", ["", "  ", "—"])
def test_name_cannot_be_cleared(client, profile_dir, name) -> None:
    client.post("/profile", data={**PROFILE, "cv_text": "Ana Prueba, enfermera"})
    before = _files(profile_dir)
    reply = client.post("/profile", data={**PROFILE, "candidate_name": name}, follow_redirects=False)
    assert reply.status_code == 400 and 'id="candidate_name-error"' in reply.text
    assert _files(profile_dir) == before


def test_page_warns_when_there_is_no_name_to_hide(client, profile_dir) -> None:
    assert "Falta tu nombre" in client.get("/profile").text
    client.post("/profile", data=PROFILE)
    assert "Falta tu nombre" not in client.get("/profile").text


def test_damaged_saved_cv_is_asked_again_and_nothing_is_written(client, profile_dir) -> None:
    profile_dir.mkdir()
    (profile_dir / "cv.pdf").write_bytes(b"%PDF-roto")
    before = _files(profile_dir)
    data = {**PROFILE, "linkedin_text": "nuevo"}
    reply = client.post("/profile", data=data, follow_redirects=False)
    assert reply.status_code == 400 and _files(profile_dir) == before
    assert "dañado" in reply.text.split('id="cv_file-error"')[1].split("</strong>")[0]
    fixed = client.post(
        "/profile", data=data, files={"cv_file": ("cv.pdf", _pdf("Triaje"), "application/pdf")}, follow_redirects=False
    )
    assert fixed.status_code == 303


# --- joboffers ----------------------------------------------------------------------


@pytest.mark.parametrize(("has_profile", "path"), [(False, "/profile"), (True, "/")])
def test_launch_opens_the_page_that_is_needed(profile_dir, monkeypatch, has_profile, path) -> None:
    if has_profile:
        profile_dir.mkdir()
        (profile_dir / "cv.pdf").write_bytes(b"%PDF-roto")  # no se abre: un PDF dañado no impide arrancar
    opened = threading.Event()
    urls: list[str] = []

    monkeypatch.chdir(Path.cwd())  # cmd_launch cambia de carpeta
    monkeypatch.setenv("APP_AUTH_TOKEN", "secreto")
    get_settings.cache_clear()
    monkeypatch.setattr(cli, "_port_busy", lambda _port: False)
    monkeypatch.setattr(cli, "cmd_init_db", lambda: 0)
    monkeypatch.setattr(cli.httpx, "get", lambda *_a, **_k: type("R", (), {"status_code": 200}))
    monkeypatch.setattr(cli, "_open_url", lambda url: (urls.append(url), opened.set()))
    monkeypatch.setattr(cli.uvicorn, "run", lambda *_a, **_k: opened.wait(5))
    assert cli.cmd_launch() == 0
    base, _, ticket = urls[0].partition("?ticket=")
    assert base == f"http://127.0.0.1:8000{path}" and ticket and "secreto" not in urls[0]


def test_ticket_works_on_the_profile_page(client, monkeypatch) -> None:
    monkeypatch.setenv("APP_AUTH_TOKEN", "secreto")
    get_settings.cache_clear()
    reply = client.get(f"/profile?ticket={mint_login_ticket()}", follow_redirects=False)
    assert reply.status_code == 303 and reply.headers["location"] == "/profile"
    assert client.get("/profile").status_code == 200


# --- cv.pdf dañado y puntuar sin IA ---------------------------------------------------


@pytest.fixture
def damaged_cv(profile_dir) -> Path:
    profile_dir.mkdir()
    (profile_dir / "preferences.yaml").write_text(
        "target_roles: [Enfermera]\nanonymize: {candidate_name: Ana Prueba}\n", encoding="utf-8"
    )
    (profile_dir / "cv.pdf").write_bytes(b"%PDF-roto")
    return profile_dir


def _pending_job() -> int:
    with db_mod.get_session_factory()() as db:
        job = Job(source="manual", dedup_key="p|1", title="Enfermera", company="Clínica", scoring_status="pending_score")
        db.add(job)
        db.commit()
        return job.id


def _job_state(job_id: int) -> tuple[str, int]:
    with db_mod.get_session_factory()() as db:
        job = db.get(Job, job_id)
        return job.scoring_status, job.score_attempts


def test_damaged_cv_shows_a_message_in_every_ai_action(client, damaged_cv, monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    get_settings.cache_clear()
    job_id = _pending_job()
    for url, data in (
        ("/actions/score", {}),
        (f"/jobs/{job_id}/generate", {"doc_type": "cover_letter"}),
        (f"/jobs/{job_id}/quick-pack", {}),
        ("/gaps/projects/generate", {"custom_goal": "practicar"}),
    ):
        reply = client.post(url, data=data)
        assert reply.status_code == 200 and "No se puede leer tu CV en PDF" in reply.text, url
    assert _job_state(job_id) == ("pending_score", 0)


def test_damaged_cv_does_not_complete_the_project(client, damaged_cv) -> None:
    with db_mod.get_session_factory()() as db:
        proposal = ProjectProposal(title="Triaje", summary="s", difficulty="basico", provider="x", status="en_curso")
        db.add(proposal)
        db.commit()
        pid = proposal.id
    reply = client.post(f"/gaps/projects/{pid}/status", data={"status": "completado"})
    assert reply.status_code == 200 and "No se puede leer tu CV en PDF" in reply.text
    assert not (damaged_cv / "projects.md").exists()
    with db_mod.get_session_factory()() as db:
        assert db.get(ProjectProposal, pid).status == "en_curso"


def test_damaged_cv_does_not_stop_the_scheduled_job_or_the_command(client, damaged_cv, monkeypatch, capsys) -> None:
    from jobradar.web import scheduler

    digests: list = []
    monkeypatch.setattr(scheduler, "run_ingestion", lambda _db: [])
    monkeypatch.setattr(scheduler, "has_alert_channel_configured", lambda: True)
    monkeypatch.setattr(scheduler, "send_daily_digest", lambda _db: digests.append(1) or {"count": 0})
    scheduler.run_scheduled_refresh()
    assert digests == [1]
    assert cli.main(["profile", "build"]) == 1
    assert "No se puede leer tu CV en PDF" in capsys.readouterr().out


@pytest.mark.parametrize("name", ["", "gemini", "groq", "agy"])
def test_scoring_without_a_connected_ai_does_not_spend_attempts(client, profile_dir, name) -> None:
    client.post("/profile", data={**PROFILE, "cv_text": "Triaje"})
    job_id = _pending_job()
    for _ in range(3):
        reply = client.post("/actions/score", data={"provider_name": name})
        assert "Conecta una IA" in reply.text
    assert _job_state(job_id) == ("pending_score", 0)


# --- Sueldos ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("typed", "saved"),
    [
        ("25.000", 25000), ("25,000", 25000), ("25 000", 25000), ("25\u00a0000 €", 25000), ("25.000 €", 25000),
        ("25.000,50 euros", 25000), ("25k", 25000), ("25,5 K€", 25500), ("25000", 25000), ("1.250.000", 1250000),
        ("25 000,50", 25000), ("25,000.50", 25000), ("25000,50", 25000), ("25.5k", 25500), ("25keur", 25000), ("25,5 keuros", 25500),
        ("", 0), ("  ", 0), ("0", 0), ("0 €", 0),
    ],
)  # fmt: skip
def test_salary_is_understood_as_people_write_it(client, typed, saved) -> None:
    reply = client.post("/profile", data={**PROFILE, "min_target_gross_eur": typed}, follow_redirects=False)
    assert reply.status_code == 303
    assert load_preferences().salary.min_target_gross_eur == saved
    field = client.get("/profile").text.split('id="min_target_gross_eur"')[1].split("/>")[0]
    assert 'type="text"' in field and 'inputmode="numeric"' in field
    assert f'value="{saved or ""}"' in field
    client.post("/profile", data={**PROFILE, "min_target_gross_eur": str(saved or "")})  # guardar otra vez no lo cambia
    assert load_preferences().salary.min_target_gross_eur == saved


@pytest.mark.parametrize("typed", ["a convenir", "-5", "25.00.0", "25 30", "20.000-25.000", "25.000 000", "25k al mes", "9" * 400, "25.000.50", "25,000,5", "25,5", "25.50 €", "25.000k", "25000k"])
@pytest.mark.parametrize("field", ["current_gross_eur", "min_target_gross_eur", "three_year_goal_eur"])
def test_text_that_is_not_a_salary_is_rejected_beside_its_field(client, profile_dir, field, typed) -> None:
    reply = client.post("/profile", data={**PROFILE, field: typed})
    assert reply.status_code == 400 and not profile_dir.exists()
    shown = reply.text.split(f'id="{field}"')[1].split("</label>")[0]
    assert f'value="{typed}"' in shown and 'aria-invalid="true"' in shown
    assert "no parece un sueldo" in shown.split(f'id="{field}-error"')[1]


# --- Permisos de un `.env` que ya existía ----------------------------------------------


@pytest.fixture
def home_env() -> Path:
    """El `.env` de la carpeta de datos de las pruebas; conftest lo borra antes de cada una."""
    return Path(os.environ["JOBOFFERS_HOME"]) / ".env"


def test_start_closes_an_open_env_file(home_env, client) -> None:
    home_env.write_text(f"GEMINI_API_KEY={KEY}\n")
    home_env.chmod(0o644)
    with TestClient(create_app()):
        assert stat.S_IMODE(home_env.stat().st_mode) == 0o600
    assert home_env.read_text() == f"GEMINI_API_KEY={KEY}\n"


@pytest.mark.parametrize("problem", ["ajeno", "chmod", "sin archivo"])
def test_env_permissions_never_stop_the_start(home_env, client, monkeypatch, problem) -> None:
    if problem != "sin archivo":
        home_env.write_text("")
        home_env.chmod(0o644)

    def fail(*_args, **_kwargs):
        raise PermissionError

    if problem == "ajeno":
        monkeypatch.setattr(os, "getuid", lambda: 987654)
    monkeypatch.setattr(Path, "chmod", fail)
    with TestClient(create_app()) as started:
        assert started.get("/health").status_code == 200
