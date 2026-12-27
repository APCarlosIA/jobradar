"""GeminiApiProvider: SDK `google-genai` con rate limiting y backoff."""

from __future__ import annotations

import time
from typing import Any

from jobradar.models import JobScoreOutput
from jobradar.scoring.providers.base import (
    DEFAULT_GENERATION_MAX_TOKENS,
    DEFAULT_SCORING_MAX_TOKENS,
    LLMProvider,
    ProviderError,
    QuotaExhaustedError,
    describe_sdk_error,
    extract_json_array,
    sdk_error_code,
)


class GeminiApiProvider(LLMProvider):
    """Proveedor basado en Google AI Studio (`google-genai`)."""

    name = "gemini"
    supports_system_instruction = True

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-3.5-flash-lite",
        min_interval_sec: float = 1.0,
        client: Any | None = None,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.min_interval_sec = min_interval_sec
        self._last_call = 0.0
        self._client = client
        self.last_usage: tuple[int, int] = (0, 0)

    def _get_client(self):
        if self._client is not None:
            return self._client
        if not self.api_key:
            raise ProviderError("Falta GEMINI_API_KEY en `.env`.")
        from google import genai

        self._client = genai.Client(api_key=self.api_key)
        return self._client

    def _call_with_backoff(
        self,
        prompt: str,
        json_mode: bool = False,
        *,
        system_instruction: str | None = None,
        max_output_tokens: int | None = None,
    ) -> str:
        client = self._get_client()
        elapsed = time.monotonic() - self._last_call
        if elapsed < self.min_interval_sec:
            time.sleep(self.min_interval_sec - elapsed)

        config: dict[str, Any] = {}
        if json_mode:
            config = {"response_mime_type": "application/json", "response_schema": list[JobScoreOutput]}
        # Desde Gemini 3 la temperatura y thinking_budget están retirados; 3.5 Flash-Lite ya razona lo mínimo
        if "2.5-flash" in self.model:
            config["temperature"] = 0.0 if json_mode else 0.2
            if json_mode:
                config["thinking_config"] = {"thinking_budget": 0}
        if system_instruction:
            config["system_instruction"] = system_instruction
        if max_output_tokens is not None:
            config["max_output_tokens"] = max_output_tokens

        for attempt in range(3):
            try:
                self._last_call = time.monotonic()
                resp = client.models.generate_content(
                    model=self.model,
                    contents=prompt,
                    config=config,
                )
                meta = getattr(resp, "usage_metadata", None)
                in_tok = int(getattr(meta, "prompt_token_count", 0) or 0) if meta else 0
                cand_tok = int(getattr(meta, "candidates_token_count", 0) or 0) if meta else 0
                thought_tok = int(getattr(meta, "thoughts_token_count", 0) or 0) if meta else 0
                self.last_usage = (in_tok, cand_tok + thought_tok)
                return str(getattr(resp, "text", "") or "")
            except Exception as exc:  # noqa: BLE001
                if sdk_error_code(exc) == 429:
                    if attempt < 2:
                        time.sleep(2 ** (attempt + 1))
                        continue
                    raise QuotaExhaustedError(f"Cuota de Gemini agotada ({describe_sdk_error(exc)}).") from None
                raise ProviderError(f"Error en Gemini API ({describe_sdk_error(exc)}).") from None
        raise ProviderError("Error en Gemini API.")

    def score_batch(
        self,
        prompt: str,
        *,
        system_instruction: str | None = None,
        max_output_tokens: int | None = DEFAULT_SCORING_MAX_TOKENS,
    ) -> list[JobScoreOutput]:
        raw = self._call_with_backoff(
            prompt,
            json_mode=True,
            system_instruction=system_instruction,
            max_output_tokens=max_output_tokens,
        )
        return extract_json_array(raw)

    def generate_text(
        self,
        prompt: str,
        *,
        system_instruction: str | None = None,
        max_output_tokens: int | None = DEFAULT_GENERATION_MAX_TOKENS,
    ) -> str:
        return self._call_with_backoff(
            prompt,
            json_mode=False,
            system_instruction=system_instruction,
            max_output_tokens=max_output_tokens,
        )
