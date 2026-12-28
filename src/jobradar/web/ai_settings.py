"""Validación y guardado en el `.env` de la IA elegida y de las claves de las fuentes de ofertas."""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import threading
from pathlib import Path

import httpx
from dotenv import dotenv_values, set_key
from pydantic import ValidationError

from jobradar.config import Settings, get_settings
from jobradar.scoring.providers.base import ProviderError, describe_validation_error
from jobradar.scoring.providers.openai_compatible import OpenAICompatibleProvider

# Sin AGY_BIN: es un programa que se ejecuta y no debe poder cambiarse desde una página
AI_VARS = frozenset({
    "DEFAULT_LLM_PROVIDER", "GEMINI_API_KEY", "GEMINI_MODEL", "GROQ_API_KEY", "GROQ_MODEL", "AGY_MODEL",
    "LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL",
})
SOURCE_VARS = frozenset(
    {"ADZUNA_APP_ID", "ADZUNA_APP_KEY", "JOOBLE_API_KEY", "INFOJOBS_CLIENT_ID", "INFOJOBS_CLIENT_SECRET", "RAPIDAPI_KEY"}
)
_PROVIDERS = {"gemini", "groq", "agy", "compatible"}
_KEY_LIKE = re.compile(r"(?<![A-Za-z0-9])(?:sk-|gsk_|AIza)[\w-]{16,}")  # OpenAI y Claude, Groq, Google
_save_lock = threading.Lock()


def hidden_by_system() -> list[str]:
    """Variables del sistema que mandan sobre el `.env`, también vacías; `Settings` no distingue mayúsculas."""
    return sorted((AI_VARS | SOURCE_VARS) & {name.upper() for name in os.environ})


def _read_settings(env_file: Path) -> Settings:
    try:
        return Settings(_env_file=env_file)
    except ValidationError as exc:
        raise ProviderError(f"Hay ajustes no válidos en .env: {describe_validation_error(exc)}.") from None


def _origin(url: str) -> tuple | None:
    try:
        parsed = httpx.URL(url.strip())
        return parsed.scheme, parsed.host, parsed.port
    except (httpx.InvalidURL, ValueError):
        return None


def _validate(values: dict[str, str], allowed: frozenset[str]) -> None:
    if not values.keys() <= allowed:
        raise ProviderError("Ese ajuste no se puede cambiar desde aquí.")
    for name, value in values.items():
        if not value.isprintable() or ((name.endswith("_API_KEY") or name in SOURCE_VARS) and not value.isascii()):
            raise ProviderError(f"{name} contiene saltos de línea o caracteres no válidos; cópialo de nuevo.")
        if not name.endswith("_API_KEY") and _KEY_LIKE.search(value):
            raise ProviderError(f"{name} parece una clave: pégala en la casilla de la clave.")
    if values.get("DEFAULT_LLM_PROVIDER", "gemini") not in _PROVIDERS:
        raise ProviderError("Elige una de las IA de la lista.")
    if "LLM_BASE_URL" in values:
        OpenAICompatibleProvider(values["LLM_BASE_URL"], values.get("LLM_API_KEY", ""), values.get("LLM_MODEL", ""))


def _write_values(copy: Path, values: dict[str, str]) -> None:
    before = dotenv_values(copy, encoding="utf-8")
    for name, value in values.items():
        for key in [k for k in before if k.upper() == name] or [name]:
            if before.get(key) != value:  # lo que no cambia conserva su línea y su comentario
                # dotenv expande `${...}` incluso entre comillas: `${:-$}` se lee como un `$` literal
                set_key(copy, key, value.replace("${", "${:-$}{"), encoding="utf-8")


def save_ai_settings(values: dict[str, str], env_file: Path) -> None:
    """Guarda los ajustes de la IA de forma atómica; si algo falla lanza `ProviderError` y el archivo no cambia.

    Al cambiar de servidor sin clave nueva se borra la anterior: no debe llegar a otro sitio.
    """
    _save(values, env_file, AI_VARS)


def save_source_keys(values: dict[str, str], env_file: Path) -> None:
    """Guarda claves de fuentes de ofertas con las mismas garantías que la IA."""
    _save(values, env_file, SOURCE_VARS)


def _save(values: dict[str, str], env_file: Path, allowed: frozenset[str]) -> None:
    _validate(values, allowed)
    copy: Path | None = None
    try:
        with _save_lock:
            target = env_file.resolve()  # si es un enlace, se conserva y cambia el archivo real
            if "LLM_BASE_URL" in values and "LLM_API_KEY" not in values:
                old_url = _read_settings(target).llm_base_url
                if _origin(old_url) != _origin(values["LLM_BASE_URL"]):
                    values = {**values, "LLM_API_KEY": ""}

            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            handle, name = tempfile.mkstemp(prefix=".env.", dir=target.parent)  # nace con permisos 0600
            copy = Path(name)
            with os.fdopen(handle, "wb") as file:
                if target.exists():
                    file.write(target.read_bytes())
            _write_values(copy, values)

            saved = _read_settings(copy)
            wrong = {key for key, value in values.items() if getattr(saved, key.lower()) != value}
            if hidden := sorted(wrong.intersection(hidden_by_system())):
                raise ProviderError(
                    f"No se ha guardado nada: {', '.join(hidden)} está fijado fuera de esta página, en las variables "
                    "del sistema o de Docker. Quítalo de allí, reinicia Job Radar y vuelve a guardar."
                )
            if wrong:
                raise ProviderError(f"No se ha podido guardar {', '.join(sorted(wrong))}; no se ha cambiado nada.")
            os.replace(copy, target)
            get_settings.cache_clear()
    except (OSError, UnicodeError):
        raise ProviderError(f"No se ha podido leer o escribir {env_file}; no se ha cambiado nada.") from None
    finally:
        if copy is not None:
            copy.unlink(missing_ok=True)


def values_from_form(option: str, api_key: str, base_url: str, model: str) -> dict[str, str]:
    """Traduce el formulario de `/ai` a variables; una clave en blanco no se incluye y así se conserva."""
    api_key, base_url, model = api_key.strip(), base_url.strip(), model.strip()
    settings = get_settings()
    if option in {"api", "local"}:
        if option == "local" and not OpenAICompatibleProvider(base_url, "", model).is_local:
            raise ProviderError("Un modelo local tiene que estar en este equipo: usa una dirección como http://127.0.0.1.")
        values = {"DEFAULT_LLM_PROVIDER": "compatible", "LLM_BASE_URL": base_url, "LLM_MODEL": model}
        key_name = "LLM_API_KEY"
    elif option in {"gemini", "groq"}:
        if not api_key and not getattr(settings, f"{option}_api_key"):
            raise ProviderError("Falta la clave de API: pégala en su casilla.")
        values = {"DEFAULT_LLM_PROVIDER": option}
        if model:
            values[f"{option.upper()}_MODEL"] = model
        key_name = f"{option.upper()}_API_KEY"
    elif option == "agy":
        if not shutil.which(settings.agy_bin):
            raise ProviderError("No se encuentra Antigravity CLI (`agy`) en este equipo: instálalo e inicia sesión antes.")
        return {"DEFAULT_LLM_PROVIDER": "agy", **({"AGY_MODEL": model} if model else {})}
    else:
        raise ProviderError("Elige una de las IA de la lista.")
    return {**values, key_name: api_key} if api_key else values


def check_adzuna(app_id: str, app_key: str) -> None:
    """Una consulta mínima. Los errores no repiten la URL: lleva la clave."""
    if not app_id or not app_key:
        raise ProviderError("Falta el ID o la clave de Adzuna: pégalos y guarda.")
    try:
        response = httpx.get(
            "https://api.adzuna.com/v1/api/jobs/es/search/1",
            params={"app_id": app_id, "app_key": app_key, "results_per_page": 1},
            timeout=20,
        )
    except httpx.HTTPError:
        raise ProviderError("No se ha podido conectar con Adzuna. Revisa tu conexión y vuelve a probar.") from None
    if response.status_code in {401, 403}:
        raise ProviderError("Adzuna rechaza el ID o la clave: cópialos de nuevo desde developer.adzuna.com.")
    if response.status_code != 200:
        raise ProviderError(f"Adzuna ha respondido con el error {response.status_code}. Prueba más tarde.")
