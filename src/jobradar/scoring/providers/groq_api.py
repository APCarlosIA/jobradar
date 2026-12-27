"""GroqProvider: proveedor de respaldo opcional con el SDK oficial `groq`."""

from __future__ import annotations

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
)


class GroqProvider(LLMProvider):
    """Proveedor opcional basado en Groq API."""

    name = "groq"
    supports_system_instruction = True

    def __init__(
        self,
        api_key: str,
        model: str = "llama-3.3-70b-versatile",
        client: Any | None = None,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self._client = client
        self.last_usage: tuple[int, int] = (0, 0)

    def _get_client(self):
        if self._client is not None:
            return self._client
        if not self.api_key:
            raise ProviderError("Falta GROQ_API_KEY en `.env`.")
        from groq import Groq

        self._client = Groq(api_key=self.api_key)
        return self._client

    def _complete(
        self,
        prompt: str,
        *,
        system_instruction: str | None = None,
        max_output_tokens: int | None = None,
    ) -> str:
        client = self._get_client()
        messages: list[dict[str, str]] = []
        if system_instruction:
            messages.append({"role": "system", "content": system_instruction})
        messages.append({"role": "user", "content": prompt})
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.2,
        }
        if max_output_tokens is not None:
            kwargs["max_tokens"] = max_output_tokens
        try:
            resp = client.chat.completions.create(**kwargs)
            usage = getattr(resp, "usage", None)
            in_tok = int(getattr(usage, "prompt_tokens", 0) or 0) if usage else 0
            out_tok = int(getattr(usage, "completion_tokens", 0) or 0) if usage else 0
            self.last_usage = (in_tok, out_tok)
            return str(resp.choices[0].message.content or "")
        except Exception as exc:  # noqa: BLE001
            msg = str(exc).lower()
            if "429" in msg or "rate" in msg or "quota" in msg:
                raise QuotaExhaustedError(f"Cuota de Groq agotada ({describe_sdk_error(exc)}).") from None
            raise ProviderError(f"Error en Groq API ({describe_sdk_error(exc)}).") from None

    def score_batch(
        self,
        prompt: str,
        *,
        system_instruction: str | None = None,
        max_output_tokens: int | None = DEFAULT_SCORING_MAX_TOKENS,
    ) -> list[JobScoreOutput]:
        return extract_json_array(
            self._complete(
                prompt,
                system_instruction=system_instruction,
                max_output_tokens=max_output_tokens,
            )
        )

    def generate_text(
        self,
        prompt: str,
        *,
        system_instruction: str | None = None,
        max_output_tokens: int | None = DEFAULT_GENERATION_MAX_TOKENS,
    ) -> str:
        return self._complete(
            prompt,
            system_instruction=system_instruction,
            max_output_tokens=max_output_tokens,
        )
