"""Fixtures globales de aislamiento para pytest (evita leer/modificar profile/ o inbox/ reales)."""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _isolate_local_dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROFILE_DIR", str(tmp_path / "profile"))
    monkeypatch.setenv("INBOX_DIR", str(tmp_path / "inbox"))
