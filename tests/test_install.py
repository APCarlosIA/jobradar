"""Rutas de datos/recursos e instalación fuera del repositorio."""

from __future__ import annotations

import os
import socket
import sqlite3
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from jobradar import __main__ as cli
from jobradar import config
from jobradar.config import get_settings

ROOT = Path(__file__).resolve().parents[1]


def _checkout(tmp_path: Path) -> Path:
    (tmp_path / "pyproject.toml").write_text("", encoding="utf-8")
    return tmp_path


def test_suite_never_uses_repo_data() -> None:
    home = Path(os.environ["JOBOFFERS_HOME"])
    assert home / ".env" == config.ENV_FILE
    assert not config.ENV_FILE.is_relative_to(ROOT)
    assert get_settings().database_url == f"sqlite:///{home / 'jobradar.db'}"
    assert not home.is_relative_to(ROOT)


def test_checkout_keeps_current_paths(tmp_path) -> None:
    root = _checkout(tmp_path)
    assert config.resolve_paths(root, root / "src" / "jobradar", {}) == (root, root)


def test_installed_uses_home(tmp_path) -> None:
    pkg = tmp_path / "site-packages" / "jobradar"
    assert config.resolve_paths(tmp_path, pkg, {}) == (Path.home() / ".joboffers", pkg / "_data")


def test_home_override(tmp_path, monkeypatch) -> None:
    pkg = tmp_path / "jobradar"
    assert config.resolve_paths(tmp_path, pkg, {"JOBOFFERS_HOME": "/x"}) == (Path("/x"), pkg / "_data")
    root = _checkout(tmp_path)
    assert config.resolve_paths(root, pkg, {"JOBOFFERS_HOME": "/x"}) == (Path("/x"), root)
    # Vacía = sin definir; relativa = absoluta, porque el lanzador cambia de carpeta
    assert config.resolve_paths(root, pkg, {"JOBOFFERS_HOME": ""}) == (root, root)
    monkeypatch.chdir(tmp_path)
    assert config.resolve_paths(root, pkg, {"JOBOFFERS_HOME": "datos"})[0] == Path.cwd() / "datos"
    monkeypatch.setenv("HOME", str(tmp_path))
    assert config.resolve_paths(root, pkg, {"JOBOFFERS_HOME": "~/j"})[0] == tmp_path / "j"


def _run_cli(tmp_path: Path, *args: str) -> subprocess.CompletedProcess:
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "JOBOFFERS_HOME": "~/nueva/casa",
        "PYTHONPATH": str(ROOT / "src"),
    }
    return subprocess.run(
        [sys.executable, "-m", "jobradar", *args], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60
    )


def test_init_db_creates_private_data_dir(tmp_path) -> None:
    res = _run_cli(tmp_path, "init-db")
    assert res.returncode == 0, res.stderr
    assert "ejemplo cargadas: 5" in res.stdout
    data = tmp_path / "nueva" / "casa"
    assert data.stat().st_mode & 0o777 == 0o700
    with sqlite3.connect(data / "jobradar.db") as db:
        assert db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 5


def test_profile_build_creates_private_data_dir(tmp_path) -> None:
    res = _run_cli(tmp_path, "profile", "build")
    data = tmp_path / "nueva" / "casa"
    assert data.is_dir(), res.stderr
    assert data.stat().st_mode & 0o777 == 0o700


def _forbid_launch(monkeypatch) -> list:
    calls: list = []
    monkeypatch.setattr(cli.webbrowser, "open", lambda *a, **k: calls.append("browser"))
    monkeypatch.setattr(cli.subprocess, "run", lambda *a, **k: calls.append("open"))
    monkeypatch.setattr(cli.uvicorn, "run", lambda *a, **k: calls.append("uvicorn"))
    return calls


def test_launch_rejects_busy_port(tmp_path, monkeypatch, capsys) -> None:
    calls = _forbid_launch(monkeypatch)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "init_db", lambda: calls.append("init_db"))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        port = sock.getsockname()[1]
        monkeypatch.setenv("PORT", str(port))
        get_settings.cache_clear()
        assert cli.cmd_launch() == 1
    out = capsys.readouterr().out
    assert str(port) in out and "PORT=" in out
    assert calls == []


class _Health(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"status":"ok"}')

    def log_message(self, *args) -> None:
        pass


def test_browser_opens_when_health_responds_ignoring_proxy(monkeypatch) -> None:
    opened: list[str] = []
    monkeypatch.setattr(cli, "_open_url", opened.append)
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:9")
    with ThreadingHTTPServer(("127.0.0.1", 0), _Health) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        cli._open_when_ready(f"http://127.0.0.1:{server.server_port}", "", timeout=5)
        cli._open_when_ready(f"http://127.0.0.1:{server.server_port}", "secreto", timeout=5)
        server.shutdown()
    assert opened[0] == f"http://127.0.0.1:{server.server_port}/"
    assert "/?ticket=" in opened[1] and "secreto" not in opened[1]


def test_browser_wait_gives_up(monkeypatch, capsys) -> None:
    opened: list[str] = []
    monkeypatch.setattr(cli, "_open_url", opened.append)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))  # sin listen: nadie responde
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        cli._open_when_ready(url, "", timeout=0.3)
    assert opened == []
    assert url in capsys.readouterr().out


def test_eval_runs_outside_repo_and_sdist_includes_english_readme(tmp_path) -> None:
    import tomllib

    res = _run_cli(tmp_path, "eval", "--provider", "heuristic")
    assert res.returncode == 0, res.stderr
    assert "Spearman" in res.stdout
    assert not (tmp_path / "nueva" / "casa" / "jobradar.db").exists()

    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    sdist_files = pyproject["tool"]["hatch"]["build"]["targets"]["sdist"]["only-include"]
    assert "README.en.md" in sdist_files
    assert (ROOT / "README.en.md").is_file()
    assert "README.en.md" in (ROOT / "README.md").read_text(encoding="utf-8").splitlines()[0]
    assert "README.md" in (ROOT / "README.en.md").read_text(encoding="utf-8").splitlines()[0]


def test_english_readme_has_accurate_source_count_privacy_and_baseline_framing() -> None:
    en_text = (ROOT / "README.en.md").read_text(encoding="utf-8")
    es_text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "20+ open feeds" not in en_text
    assert "What is not redacted" in en_text
    assert "European Economic Area" in en_text
    assert "Antigravity" in en_text and "terms" in en_text.lower()
    assert "non-LLM" in en_text
    assert "sin LLM" in es_text
