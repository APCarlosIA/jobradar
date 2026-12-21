"""Fixtures globales de aislamiento para pytest (evita leer/modificar profile/ o inbox/ reales)."""

from __future__ import annotations

from pathlib import Path

import pytest

from jobradar.config import get_settings


@pytest.fixture(autouse=True)
def _isolate_local_dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    default_profile = tmp_path / "_default_profile"
    monkeypatch.setenv("PROFILE_DIR", str(default_profile))
    # Perfil mínimo para que scoring/generación no se bloqueen por "perfil vacío"
    default_profile.mkdir()
    (default_profile / "cv.md").write_text("# CV\nPython, FastAPI\n", encoding="utf-8")
    (default_profile / "preferences.yaml").write_text(
        "anonymize:\n  enabled: true\n  candidate_name: Test Person\n", encoding="utf-8"
    )
    monkeypatch.setenv("INBOX_DIR", str(tmp_path / "inbox"))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
