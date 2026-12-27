"""Proveedores LLM intercambiables."""

import shutil
from contextlib import suppress

from jobradar.config import get_settings
from jobradar.scoring.providers.agy_cli import AgyCliProvider
from jobradar.scoring.providers.base import LLMProvider, ProviderError
from jobradar.scoring.providers.gemini_api import GeminiApiProvider
from jobradar.scoring.providers.groq_api import GroqProvider
from jobradar.scoring.providers.openai_compatible import OpenAICompatibleProvider


def default_provider_name() -> str:
    """Nombre normalizado del proveedor elegido (`DEFAULT_LLM_PROVIDER`)."""
    return get_settings().default_llm_provider.strip().lower()


def get_provider(name: str | None = None) -> LLMProvider:
    """Instancia el proveedor pedido o, sin nombre, el elegido; uno desconocido es un error."""
    settings = get_settings()
    chosen = (name or "").strip().lower() or default_provider_name()
    if chosen == "gemini":
        return GeminiApiProvider(api_key=settings.gemini_api_key, model=settings.gemini_model)
    if chosen == "groq":
        return GroqProvider(api_key=settings.groq_api_key, model=settings.groq_model)
    if chosen == "agy":
        return AgyCliProvider(agy_bin=settings.agy_bin, model=settings.agy_model)
    if chosen == "compatible":
        return OpenAICompatibleProvider(settings.llm_base_url, settings.llm_api_key, settings.llm_model)
    raise ProviderError("IA desconocida o sin elegir. Opciones: gemini, groq, agy o compatible.")


def configured_providers() -> list[tuple[str, str]]:
    """Proveedores con lo necesario para usarse, como `(nombre, etiqueta)`."""
    settings = get_settings()
    found = []
    if settings.gemini_api_key:
        found.append(("gemini", "Gemini"))
    if settings.groq_api_key:
        found.append(("groq", "Groq"))
    if shutil.which(settings.agy_bin):
        found.append(("agy", "Agy"))
    with suppress(ProviderError):  # sin URL o modelo válidos no se ofrece
        found.append(("compatible", "Modelo local" if get_provider("compatible").is_local else "Otra API"))
    return found


def provider_label(name: str) -> str:
    """Nombre legible de un proveedor guardado, aunque ya no esté configurado."""
    if name == "compatible":
        return dict(configured_providers()).get(name, "Otra API")
    return name.capitalize()


def is_default_configured() -> bool:
    """Indica si el proveedor elegido, y no otro, tiene lo necesario."""
    return default_provider_name() in dict(configured_providers())
