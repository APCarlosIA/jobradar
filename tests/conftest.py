"""Fixtures globales de aislamiento para pytest (evita leer/modificar profile/ o inbox/ reales)."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

import pytest

# Antes de importar jobradar: config fija las rutas al importarse y no deben ser las reales.
_HOME = Path(tempfile.mkdtemp(prefix="joboffers-tests-")).resolve()
os.environ["JOBOFFERS_HOME"] = str(_HOME)
for _name in list(os.environ):
    _key = _name.upper()
    if _key.startswith("LLM_") or _key.endswith("_API_KEY") or _key in {"DEFAULT_LLM_PROVIDER", "DATABASE_URL", "ADZUNA_APP_ID", "ADZUNA_APP_KEY", "INFOJOBS_CLIENT_ID", "INFOJOBS_CLIENT_SECRET", "RAPIDAPI_KEY"}:
        del os.environ[_name]

from jobradar.config import get_settings  # noqa: E402


def pytest_unconfigure() -> None:
    shutil.rmtree(_HOME, ignore_errors=True)


@pytest.fixture(autouse=True)
def _isolate_local_dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # Nunca ENV_FILE: si el aislamiento fallara, se borraría el .env real.
    (_HOME / ".env").unlink(missing_ok=True)
    default_profile = tmp_path / "_default_profile"
    monkeypatch.setenv("PROFILE_DIR", str(default_profile))
    # Perfil mínimo para que scoring/generación no se bloqueen por "perfil vacío"
    default_profile.mkdir()
    (default_profile / "cv.md").write_text("# CV\nPython, FastAPI\n", encoding="utf-8")
    (default_profile / "preferences.yaml").write_text(
        "target_roles: [AI Engineer, Applied AI Engineer]\nlocations: {allowed_cities: [Valencia]}\n"
        "anonymize:\n  enabled: true\n  candidate_name: Test Person\n", encoding="utf-8"
    )
    monkeypatch.setenv("INBOX_DIR", str(tmp_path / "inbox"))
    monkeypatch.setenv("AGY_BIN", "agy-no-instalado")  # el equipo puede tener el binario real
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
