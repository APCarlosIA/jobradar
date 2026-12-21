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


class QuotaExhaustedError(ProviderError):
    """Error específico cuando la cuota del proveedor se ha agotado."""

    def __init__(self, message: str, reset_info: str | None = None) -> None:
        super().__init__(message)
        self.reset_info = reset_info


def extract_json_array(raw_text: str) -> list[JobScoreOutput]:
    """Extrae y valida un array JSON de `JobScoreOutput` desde la respuesta del modelo."""
    cleaned = (raw_text or "").strip()
    fence_match = re.search(r"```(?:json)?\s*(\[.*?\])\s*```", cleaned, flags=re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1)
    elif not cleaned.startswith("["):
        arr_match = re.search(r"(\[.*\])", cleaned, flags=re.DOTALL)
        if arr_match:
            cleaned = arr_match.group(1)

    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise ProviderError(f"Respuesta JSON inválida del proveedor LLM: {exc}") from exc

    if not isinstance(data, list):
        raise ProviderError("Respuesta JSON inválida del proveedor LLM: se esperaba un array JSON.")

    valid: list[JobScoreOutput] = []
    errors: list[str] = []
    for idx, item in enumerate(data):
        try:
            valid.append(JobScoreOutput.model_validate(item))
        except ValidationError as exc:
            logger.warning("Elemento %s del lote LLM descartado por esquema inválido: %s", idx, exc)
            errors.append(str(exc))

    if data and not valid:
        raise ProviderError(f"Respuesta JSON inválida del proveedor LLM: {errors[0]}")
    return valid


DEFAULT_SCORING_MAX_TOKENS = 8192
DEFAULT_GENERATION_MAX_TOKENS = 2048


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
    """Contrato común para `AgyCliProvider`, `GeminiApiProvider` y `GroqProvider`."""

    name: str = "base"
    supports_system_instruction: bool = False
    last_usage: tuple[int, int] = (0, 0)

    @abstractmethod
    def score_batch(self, prompt: str) -> list[JobScoreOutput]:
        """Evalúa un lote de ofertas y devuelve resultados validados."""

    @abstractmethod
    def generate_text(self, prompt: str) -> str:
        """Genera texto Markdown (carta de presentación o CV adaptado)."""
