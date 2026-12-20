"""GeminiApiProvider: SDK `google-genai` con rate limiting y backoff."""

from __future__ import annotations

import time
from typing import Any

from jobradar.models import JobScoreOutput
from jobradar.scoring.providers.base import LLMProvider, ProviderError, QuotaExhaustedError, extract_json_array


class GeminiApiProvider(LLMProvider):
    """Proveedor basado en Google AI Studio (`google-genai`)."""

    name = "gemini"

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-2.5-flash",
        min_interval_sec: float = 1.0,
        client: Any | None = None,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.min_interval_sec = min_interval_sec
        self._last_call = 0.0
        self._client = client

    def _get_client(self):
        if self._client is not None:
            return self._client
        if not self.api_key:
            raise ProviderError("Falta GEMINI_API_KEY en `.env`.")
        from google import genai

        self._client = genai.Client(api_key=self.api_key)
        return self._client

    def _call_with_backoff(self, prompt: str, json_mode: bool = False) -> str:
        client = self._get_client()
        elapsed = time.monotonic() - self._last_call
        if elapsed < self.min_interval_sec:
            time.sleep(self.min_interval_sec - elapsed)

        config: dict[str, Any] = (
            {
                "response_mime_type": "application/json",
                "response_schema": list[JobScoreOutput],
                "temperature": 0.0,
            }
            if json_mode
            else {"temperature": 0.2}
        )
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                self._last_call = time.monotonic()
                resp = client.models.generate_content(
                    model=self.model,
                    contents=prompt,
                    config=config,
                )
                return str(getattr(resp, "text", "") or "")
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                msg = str(exc).lower()
                if "429" in msg or "quota" in msg or "resource_exhausted" in msg:
                    if attempt < 2:
                        time.sleep(2 ** (attempt + 1))
                        continue
                    raise QuotaExhaustedError(f"Cuota de Gemini agotada: {exc}") from exc
                raise ProviderError(f"Error en Gemini API: {exc}") from exc
        raise ProviderError(f"Error en Gemini API: {last_exc}")

    def score_batch(self, prompt: str) -> list[JobScoreOutput]:
        raw = self._call_with_backoff(prompt, json_mode=True)
        return extract_json_array(raw)

    def generate_text(self, prompt: str) -> str:
        return self._call_with_backoff(prompt, json_mode=False)
