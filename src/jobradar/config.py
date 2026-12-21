"""Configuración centralizada de Job Radar (.env y rutas locales)."""

from functools import lru_cache
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parent.parent.parent


class Settings(BaseSettings):
    """Configuración cargada desde variables de entorno y archivo .env."""

    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    host: str = "127.0.0.1"
    port: int = 8000
    app_auth_token: str = ""
    database_url: str = f"sqlite:///{BASE_DIR / 'jobradar.db'}"

    default_llm_provider: str = "gemini"
    max_score_batches: int = 3

    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"

    agy_bin: str = "agy"
    agy_model: str = "gemini-helium-medium"

    groq_api_key: str = ""
    groq_model: str = "llama-3.3-70b-versatile"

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

    profile_dir: Path = BASE_DIR / "profile"
    inbox_dir: Path = BASE_DIR / "inbox"
    config_dir: Path = BASE_DIR / "config"
    fixtures_dir: Path = BASE_DIR / "fixtures"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Devuelve la instancia única de Settings (cambios en `.env` requieren reiniciar; tests: `cache_clear()`)."""
    return Settings()
