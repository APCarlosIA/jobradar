"""OpenAICompatibleProvider: cualquier API con `/chat/completions` y modelos locales (Ollama, LM Studio)."""

from __future__ import annotations

import ipaddress
import secrets

import httpx

from jobradar.models import JobScoreOutput
from jobradar.scoring.providers.base import (
    InvalidReplyError,
    LLMProvider,
    ProviderError,
    QuotaExhaustedError,
    extract_json_array,
)

_FILLER = "El cielo está despejado y el río sigue su curso tranquilo entre los árboles. "
_LOCAL_CHECK_CHARS = 30_000  # unos 8.000 tokens en español, como un lote real

_STATUS_HINTS = {
    401: "la clave no es válida (LLM_API_KEY)",
    403: "la clave no tiene permiso para usar este modelo",
    404: "no existe esa dirección o ese modelo (LLM_BASE_URL y LLM_MODEL)",
}


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _token_count(value: object) -> int:
    """El contador es solo informativo: un valor absurdo cuenta como 0 y no invalida la respuesta."""
    return value if isinstance(value, int) and 0 <= value < 10**9 else 0


def _parse_base_url(base_url: str) -> httpx.URL:
    """Valida la URL con el mismo analizador que hará la petición; los errores no la repiten."""
    try:
        url = httpx.URL(base_url.strip().rstrip("/"))
        host = url.host  # se decodifica al leerlo: un punycode mal formado falla aquí
    except (httpx.InvalidURL, ValueError):
        raise ProviderError("LLM_BASE_URL no es una dirección válida.") from None
    if url.scheme not in {"http", "https"} or not host:
        raise ProviderError("Falta LLM_BASE_URL o no es una dirección http(s) completa.")
    if url.userinfo or "?" in base_url or "#" in base_url:
        raise ProviderError("LLM_BASE_URL no puede llevar usuario, contraseña ni parámetros: usa LLM_API_KEY.")
    if url.scheme == "http" and not _is_loopback(host):
        raise ProviderError("LLM_BASE_URL debe usar https: http solo se admite para modelos en este equipo.")
    return url


class OpenAICompatibleProvider(LLMProvider):
    """Proveedor sobre `httpx`; ningún error incluye la clave, el prompt ni la respuesta del servidor."""

    name = "compatible"
    supports_system_instruction = True

    def __init__(self, base_url: str, api_key: str, model: str, client: httpx.Client | None = None) -> None:
        self._base_url = _parse_base_url(base_url)
        self._api_key = api_key.strip()
        self.model = model.strip()
        if not self.model:
            raise ProviderError("Falta LLM_MODEL: indica qué modelo usar.")
        if not (self._api_key.isascii() and self._api_key.isprintable()):
            raise ProviderError("LLM_API_KEY contiene caracteres no válidos; cópiala de nuevo.")
        self.batch_size = 3 if self.is_local else LLMProvider.batch_size
        self._timeout_sec = 600 if self.is_local else 120
        self._client = client
        self.last_usage: tuple[int, int] = (0, 0)

    @property
    def is_local(self) -> bool:
        """El servidor está en este equipo (loopback)."""
        return _is_loopback(self._base_url.host)

    def _get_client(self) -> httpx.Client:
        if self._client is None:
            try:
                # En local sin variables del sistema: un proxy recibiría el perfil
                self._client = httpx.Client(trust_env=not self.is_local)
            except (ImportError, OSError, ValueError, httpx.InvalidURL):
                raise ProviderError("El proxy o los certificados configurados en el sistema no se pueden usar.") from None
        return self._client

    def _complete(self, prompt: str, system_instruction: str | None = None) -> str:
        self.last_usage = (0, 0)
        messages = [{"role": "user", "content": prompt}]
        if system_instruction:
            messages.insert(0, {"role": "system", "content": system_instruction})
        client = self._get_client()
        try:
            resp = client.post(
                f"{self._base_url}/chat/completions",
                json={"model": self.model, "messages": messages},
                headers={"Authorization": f"Bearer {self._api_key}"} if self._api_key else {},
                timeout=self._timeout_sec,
                follow_redirects=False,
            )
        except httpx.TimeoutException:
            raise ProviderError(f"El modelo no respondió en {self._timeout_sec} segundos.") from None
        except (httpx.HTTPError, httpx.InvalidURL, ValueError):
            hint = "¿Está abierto Ollama o LM Studio?" if self.is_local else "Revisa LLM_BASE_URL y tu conexión."
            raise ProviderError(f"No se pudo conectar con la IA. {hint}") from None

        if resp.status_code == 429:
            raise QuotaExhaustedError("Cuota o límite de peticiones de la API agotado.")
        if resp.is_redirect:
            raise ProviderError("La API redirige a otra dirección y no se sigue: revisa LLM_BASE_URL.")
        if resp.status_code != 200:
            hint = _STATUS_HINTS.get(resp.status_code, "la API rechazó la petición")
            if self.is_local and resp.status_code in {400, 413}:
                hint = "puede que el texto no quepa; amplía el contexto del modelo a 16.000 tokens o más"
            raise ProviderError(f"Error {resp.status_code} de la IA: {hint}.")

        try:
            data = resp.json()
            choice = data["choices"][0]
            text = choice["message"]["content"] or ""
            # Algunos modelos razonan en voz alta y a veces omiten la etiqueta de apertura
            text = text.rpartition("</think>")[2].strip()
            text.encode()  # SQLite no puede guardar sustitutos Unicode sueltos
            usage = data.get("usage") or {}
            self.last_usage = (_token_count(usage.get("prompt_tokens")), _token_count(usage.get("completion_tokens")))
        except (ValueError, KeyError, IndexError, TypeError, AttributeError, RecursionError):
            raise ProviderError("La IA respondió en un formato inesperado.") from None
        if choice.get("finish_reason") == "length":
            raise InvalidReplyError("La respuesta llegó cortada: amplía el contexto del modelo o usa otro.")
        if not text or text.startswith("<think>"):
            raise InvalidReplyError("La IA devolvió una respuesta vacía.")
        return text

    def score_batch(self, prompt: str, *, system_instruction: str | None = None) -> list[JobScoreOutput]:
        return extract_json_array(self._complete(prompt, system_instruction))

    def generate_text(self, prompt: str, *, system_instruction: str | None = None) -> str:
        return self._complete(prompt, system_instruction)

    def check_connection(self) -> None:
        """En local comprueba además que un prompt largo llega entero: algunos servidores lo recortan sin avisar."""
        if not self.is_local:
            super().check_connection()
            return
        code = secrets.token_hex(4)
        system = f"Código de comprobación: {code}. Lo que sigue es relleno.\n"
        system += (_FILLER * (_LOCAL_CHECK_CHARS // len(_FILLER) + 1))[:_LOCAL_CHECK_CHARS]
        reply = self._complete(
            "Responde solo con el código de comprobación que aparece al principio de las instrucciones.", system
        )
        if code not in reply.lower():
            raise ProviderError(
                "El modelo responde, pero no ve el principio de un texto largo. "
                "Amplía su contexto a 16.000 tokens o más (en Ollama, OLLAMA_CONTEXT_LENGTH) o usa otro modelo."
            )
