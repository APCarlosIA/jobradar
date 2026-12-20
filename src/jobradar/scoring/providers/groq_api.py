"""GroqProvider: proveedor de respaldo opcional con el SDK oficial `groq`."""

from __future__ import annotations

from typing import Any

from jobradar.models import JobScoreOutput
from jobradar.scoring.providers.base import LLMProvider, ProviderError, QuotaExhaustedError, extract_json_array


class GroqProvider(LLMProvider):
    """Proveedor opcional basado en Groq API."""

    name = "groq"

    def __init__(
        self,
        api_key: str,
        model: str = "llama-3.3-70b-versatile",
        client: Any | None = None,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self._client = client

    def _get_client(self):
        if self._client is not None:
            return self._client
        if not self.api_key:
            raise ProviderError("Falta GROQ_API_KEY en `.env`.")
        from groq import Groq

        self._client = Groq(api_key=self.api_key)
        return self._client

    def _complete(self, prompt: str) -> str:
        client = self._get_client()
        try:
            resp = client.chat.completions.create(
                model=self.model,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.2,
            )
            return str(resp.choices[0].message.content or "")
        except Exception as exc:  # noqa: BLE001
            msg = str(exc).lower()
            if "429" in msg or "rate" in msg or "quota" in msg:
                raise QuotaExhaustedError(f"Cuota de Groq agotada: {exc}") from exc
            raise ProviderError(f"Error en Groq API: {exc}") from exc

    def score_batch(self, prompt: str) -> list[JobScoreOutput]:
        return extract_json_array(self._complete(prompt))

    def generate_text(self, prompt: str) -> str:
        return self._complete(prompt)
