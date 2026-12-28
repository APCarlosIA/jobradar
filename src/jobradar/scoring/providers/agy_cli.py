"""AgyCliProvider: ejecuta `agy --output-format json` como subproceso oficial, con el prompt por stdin."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile

from jobradar.models import JobScoreOutput
from jobradar.scoring.providers.base import LLMProvider, ProviderError, QuotaExhaustedError, extract_json_array

QUOTA_PATTERNS = ("quota", "rate limit", "limit reached", "exhausted", "429", "cuota")
# Solo una hora o una duración: el resto del texto de `agy` puede repetir el prompt
_TIME = r"(?:\d{4}-\d{2}-\d{2}[ T])?\d{1,2}:\d{2}(?::\d{2})?\s?(?:[ap]m|UTC|GMT|Z)?\b|\d{4}-\d{2}-\d{2}\b|\d{1,2}\s?[ap]m\b"
_SPAN = r"\d{1,5}\s?(?:days?|hours?|hrs?|minutes?|mins?|seconds?|secs?|[dhms])"
RESET_RE = re.compile(
    rf"(?:resets?\s+(?:at|in)\s+|try again in\s+)({_TIME}|{_SPAN}(?:\s?{_SPAN})*\b)",
    flags=re.IGNORECASE,
)


class AgyCliProvider(LLMProvider):
    """Proveedor manual basado en el binario oficial `agy`.

    No lee ni reenvía tokens OAuth ni llama a endpoints internos; solo invoca
    `agy --output-format json` en un único subproceso por petición manual.
    """

    name = "agy"
    supports_system_instruction = True

    def __init__(
        self,
        agy_bin: str = "agy",
        model: str = "gemini-helium-medium",
        timeout_sec: int = 120,
    ) -> None:
        self.agy_bin = agy_bin
        self.model = model
        self.timeout_sec = timeout_sec
        self.last_usage: tuple[int, int] = (0, 0)

    def _combine_prompt(self, prompt: str, system_instruction: str | None) -> str:
        if not system_instruction:
            return prompt
        return f"INSTRUCCIONES DEL SISTEMA:\n{system_instruction}\n\n---\n\n{prompt}"

    def _run_once(self, prompt: str) -> str:
        # Ruta absoluta: `agy` no se ejecuta en la carpeta actual y una ruta relativa dejaría de valer
        binary = os.path.abspath(self.agy_bin) if os.sep in self.agy_bin else self.agy_bin
        cmd = [binary, "--output-format", "json", "--disable-slash-commands"]
        if self.model:
            cmd.extend(["--model", self.model])
        # Sin `-p`: exige el prompt como argumento, y ahí el perfil se vería en la lista de procesos
        try:
            # `agy` es un agente que lee la carpeta donde arranca, y la de datos tiene `.env` y el CV sin ocultar
            with tempfile.TemporaryDirectory(prefix="jobradar-agy-", ignore_cleanup_errors=True) as empty_dir:
                proc = subprocess.run(
                    cmd,
                    cwd=empty_dir,
                    input=prompt,
                    text=True,
                    capture_output=True,
                    timeout=self.timeout_sec,
                    check=False,
                )
        except FileNotFoundError as exc:
            raise ProviderError(
                f"No se encontró el binario '{self.agy_bin}' en el PATH. "
                "Instala Antigravity CLI (`agy`) e inicia sesión antes de usarlo."
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise ProviderError("Tiempo de espera agotado al ejecutar `agy`.") from exc

        combined_err = f"{proc.stderr or ''}\n{proc.stdout or ''}".strip()
        lower_err = combined_err.lower()

        if proc.returncode != 0:
            # Ante una opción no válida imprime su ayuda, que nombra el subcomando «account quota usage»
            if "usage of agy" not in lower_err and any(p in lower_err for p in QUOTA_PATTERNS):
                match = RESET_RE.search(combined_err)
                reset_info = match.group(1).strip() if match else None
                raise QuotaExhaustedError(
                    "Cuota de `agy` agotada. Deteniendo ejecución sin reintentos.",
                    reset_info=reset_info,
                )
            raise ProviderError(
                f"`agy` falló (código {proc.returncode}): ejecútalo en un terminal para ver el motivo."
            )

        raw_out = (proc.stdout or "").strip()
        if not raw_out and any(p in (proc.stderr or "").lower() for p in QUOTA_PATTERNS):
            raise QuotaExhaustedError("Cuota de `agy` agotada. Deteniendo ejecución sin reintentos.")
        try:
            envelope = json.loads(raw_out)
            if isinstance(envelope, dict):
                for key in ("result", "response", "text", "output", "content"):
                    if key in envelope and isinstance(envelope[key], str):
                        return envelope[key]
        except (ValueError, RecursionError):
            pass
        return raw_out

    def score_batch(
        self,
        prompt: str,
        *,
        system_instruction: str | None = None,
        max_output_tokens: int | None = None,
    ) -> list[JobScoreOutput]:
        raw = self._run_once(self._combine_prompt(prompt, system_instruction))
        return extract_json_array(raw)

    def generate_text(
        self,
        prompt: str,
        *,
        system_instruction: str | None = None,
        max_output_tokens: int | None = None,
    ) -> str:
        return self._run_once(self._combine_prompt(prompt, system_instruction))
