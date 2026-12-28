"""Interfaz base de proveedores LLM y parsing seguro de JSON por lotes."""

from __future__ import annotations

import inspect
import json
import logging
import re
from abc import ABC, abstractmethod

from pydantic import ValidationError

from jobradar.models import JobScoreOutput

logger = logging.getLogger(__name__)


class ProviderError(RuntimeError):
    """Error general de un proveedor LLM."""


class InvalidReplyError(ProviderError):
    """El modelo respondió, pero su texto no sirve: otro lote puede salir bien."""


class CutReplyError(InvalidReplyError):
    """La respuesta no cupo en el límite de tokens y llegó a medias."""


class QuotaExhaustedError(ProviderError):
    """Error específico cuando la cuota del proveedor se ha agotado."""

    def __init__(self, message: str, reset_info: str | None = None) -> None:
        super().__init__(message)
        self.reset_info = reset_info


def sdk_error_code(exc: Exception) -> int | None:
    code = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    return code if isinstance(code, int) else None


def describe_sdk_error(exc: Exception) -> str:
    """Código HTTP o tipo del error: el texto de un SDK puede traer la clave, el prompt o la respuesta entera."""
    code = sdk_error_code(exc)
    return f"código {code}" if code else type(exc).__name__


def describe_validation_error(exc: ValidationError) -> str:
    """Campos inválidos sin sus valores, que pueden repetir datos del perfil."""
    return ", ".join(f"{'.'.join(map(str, e['loc'])) or 'elemento'} ({e['type']})" for e in exc.errors())


def parse_json_list(raw_text: str) -> list:
    """Lee la lista JSON de una respuesta, aunque venga en un bloque de código, con texto o dentro de un objeto."""
    cleaned = (raw_text or "").strip()
    fence_match = re.search(r"```(?:json)?\s*([\[{].*?[\]}])\s*```", cleaned, flags=re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1)
    try:
        data = json.loads(cleaned)
    except (ValueError, RecursionError):  # ValueError: también números de miles de cifras
        arr_match = re.search(r"\[.*\]", cleaned, flags=re.DOTALL)
        try:
            data = json.loads(arr_match.group(0) if arr_match else cleaned)
        except (ValueError, RecursionError) as exc:
            raise InvalidReplyError(f"Respuesta JSON inválida del proveedor LLM: {exc}") from None

    if isinstance(data, dict):
        # {"results": [...]} o, si solo se pidió un elemento, el propio elemento suelto
        lists = (v for v in data.values() if isinstance(v, list) and v and all(isinstance(i, dict) for i in v))
        data = next(lists, [data])
    if not isinstance(data, list):
        raise InvalidReplyError("Respuesta JSON inválida del proveedor LLM: se esperaba un array JSON.")
    return data


def extract_json_array(raw_text: str) -> list[JobScoreOutput]:
    """Extrae y valida un array JSON de `JobScoreOutput` desde la respuesta del modelo."""
    data = parse_json_list(raw_text)
    valid: list[JobScoreOutput] = []
    errors: list[str] = []
    for idx, item in enumerate(data):
        try:
            valid.append(JobScoreOutput.model_validate(item))
        except ValidationError as exc:
            errors.append(describe_validation_error(exc))
            logger.warning("Elemento %s del lote LLM descartado por esquema inválido: %s", idx, errors[-1])

    if data and not valid:
        raise InvalidReplyError(f"Respuesta JSON inválida del proveedor LLM: {errors[0]}")
    return valid


DEFAULT_SCORING_MAX_TOKENS = 12288  # 25 ofertas de unos 400 tokens cada una
DEFAULT_GENERATION_MAX_TOKENS = 4096  # incluye los tokens de razonamiento en los modelos que razonan


def _accepts_kwarg(fn: object, name: str) -> bool:
    try:
        sig = inspect.signature(fn)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False
    return name in sig.parameters or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
    )


def call_score_batch(
    provider: LLMProvider,
    user_prompt: str,
    system_instruction: str | None = None,
) -> list[JobScoreOutput]:
    """Invoca `provider.score_batch` pasando `system_instruction` si la firma del método lo admite."""
    if system_instruction and _accepts_kwarg(provider.score_batch, "system_instruction"):
        return provider.score_batch(user_prompt, system_instruction=system_instruction)
    combined = f"{system_instruction}\n\n{user_prompt}" if system_instruction else user_prompt
    return provider.score_batch(combined)


def call_generate_text(
    provider: LLMProvider,
    user_prompt: str,
    system_instruction: str | None = None,
) -> str:
    """Invoca `provider.generate_text` pasando `system_instruction` si la firma del método lo admite."""
    if system_instruction and _accepts_kwarg(provider.generate_text, "system_instruction"):
        return provider.generate_text(user_prompt, system_instruction=system_instruction)
    combined = f"{system_instruction}\n\n{user_prompt}" if system_instruction else user_prompt
    return provider.generate_text(combined)


class LLMProvider(ABC):
    """Contrato común de todos los proveedores."""

    name: str = "base"
    supports_system_instruction: bool = False
    last_usage: tuple[int, int] = (0, 0)
    batch_size: int = 25
    is_local: bool = False
    retries_alone: bool = False  # reintenta de una en una las ofertas cuyo lote falló

    @abstractmethod
    def score_batch(self, prompt: str) -> list[JobScoreOutput]:
        """Evalúa un lote de ofertas y devuelve resultados validados."""

    @abstractmethod
    def generate_text(self, prompt: str) -> str:
        """Genera texto Markdown (carta de presentación o CV adaptado)."""

    def check_connection(self) -> None:
        """Hace una llamada corta real; lanza `ProviderError` con un mensaje para la persona."""
        try:
            reply = self.generate_text("Responde solo con la palabra OK.")
        except ProviderError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ProviderError(f"No se pudo usar la IA ({type(exc).__name__}).") from None
        if not reply.strip():
            raise ProviderError("La IA devolvió una respuesta vacía.")
