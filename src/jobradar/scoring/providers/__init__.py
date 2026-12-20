"""Proveedores LLM intercambiables."""

from jobradar.config import get_settings
from jobradar.scoring.providers.agy_cli import AgyCliProvider
from jobradar.scoring.providers.base import LLMProvider
from jobradar.scoring.providers.gemini_api import GeminiApiProvider
from jobradar.scoring.providers.groq_api import GroqProvider


def get_provider(name: str | None = None) -> LLMProvider:
    """Instancia el proveedor LLM solicitado (`gemini`, `agy`, `groq`)."""
    settings = get_settings()
    chosen = (name or settings.default_llm_provider or "gemini").lower().strip()
    if chosen == "agy":
        return AgyCliProvider(agy_bin=settings.agy_bin, model=settings.agy_model)
    if chosen == "groq":
        return GroqProvider(api_key=settings.groq_api_key, model=settings.groq_model)
    return GeminiApiProvider(api_key=settings.gemini_api_key, model=settings.gemini_model)
