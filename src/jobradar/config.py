"""Configuración centralizada de Job Radar (.env y rutas locales)."""

import logging
import os
from collections.abc import Mapping
from contextlib import suppress
from functools import lru_cache
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


# httpx escribe en INFO la URL completa, y algunas llevan claves (Adzuna, Telegram)
logging.getLogger("httpx").setLevel(logging.WARNING)


def resolve_paths(source_root: Path, package_dir: Path, env: Mapping[str, str]) -> tuple[Path, Path]:
    """Devuelve (datos, recursos): desde un checkout ambos son la raíz; instalado, `~/.joboffers` y `_data`."""
    checkout = (source_root / "pyproject.toml").is_file()
    resources = source_root if checkout else package_dir / "_data"
    home = env.get("JOBOFFERS_HOME")
    if home:
        # Absoluta: el lanzador cambia de carpeta y una ruta relativa acabaría en otro sitio.
        return Path(home).expanduser().absolute(), resources
    return (source_root if checkout else Path.home() / ".joboffers"), resources


_PACKAGE_DIR = Path(__file__).resolve().parent
DATA_DIR, RESOURCE_DIR = resolve_paths(_PACKAGE_DIR.parent.parent, _PACKAGE_DIR, os.environ)
ENV_FILE = DATA_DIR / ".env"


def ensure_data_dir() -> None:
    """Crea la carpeta de datos solo para el usuario; si ya existe no toca sus permisos, solo cierra `.env`."""
    DATA_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    with suppress(OSError, AttributeError):  # sin archivo, disco sin permisos o Windows: no impide arrancar
        if ENV_FILE.stat().st_uid == os.getuid():
            ENV_FILE.chmod(0o600)


class Settings(BaseSettings):
    """Configuración cargada desde variables de entorno y archivo .env."""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    port: int = 8000
    app_auth_token: str = ""
    database_url: str = f"sqlite:///{DATA_DIR / 'jobradar.db'}"

    default_llm_provider: str = "gemini"
    max_score_batches: int = 3

    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"

    agy_bin: str = "agy"
    agy_model: str = "gemini-helium-medium"

    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"

    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""

    auto_refresh_enabled: bool = False
    auto_refresh_hours: int = 6

    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    desktop_notifications_enabled: bool = False
    alert_min_score: float = 75.0
    alert_max_items: int = 3

    adzuna_app_id: str = ""
    adzuna_app_key: str = ""

    jooble_api_key: str = ""
    infojobs_client_id: str = ""
    infojobs_client_secret: str = ""
    rapidapi_key: str = ""

    imap_host: str = "imap.gmail.com"
    imap_port: int = 993
    imap_user: str = ""
    imap_password: str = ""
    imap_folder: str = "INBOX"
    imap_delete_processed: bool = False

    profile_dir: Path = DATA_DIR / "profile"
    inbox_dir: Path = DATA_DIR / "inbox"
    config_dir: Path = RESOURCE_DIR / "config"
    fixtures_dir: Path = RESOURCE_DIR / "fixtures"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Devuelve la instancia única de Settings (tras cambiar `.env`: reiniciar o `cache_clear()`)."""
    return Settings()
