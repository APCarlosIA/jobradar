"""Interfaz base de proveedores LLM y parsing seguro de JSON por lotes."""

from __future__ import annotations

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


class LLMProvider(ABC):
    """Contrato común para `AgyCliProvider`, `GeminiApiProvider` y `GroqProvider`."""

    name: str = "base"

    @abstractmethod
    def score_batch(self, prompt: str) -> list[JobScoreOutput]:
        """Evalúa un lote de ofertas y devuelve resultados validados."""

    @abstractmethod
    def generate_text(self, prompt: str) -> str:
        """Genera texto Markdown (carta de presentación o CV adaptado)."""
