"""Anonimización de PII antes de enviar datos del perfil a un modelo."""

from __future__ import annotations

import re
import unicodedata

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PHONE_RE = re.compile(
    r"(?<!\w)(?:\+\d{1,3}[\s.-]?)?(?:\(\d{2,4}\)[\s.-]?)?\d{2,4}(?:[\s.-]?\d{2,4}){1,4}(?!\w)"
)
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SEMVER_RE = re.compile(r"^\d{1,3}\.\d{1,3}\.\d{1,3}$")
YEAR_SEQUENCE_RE = re.compile(r"^(?:(?:19|20)\d{2}[\s./-]+){1,4}(?:19|20)\d{2}$")
LINKEDIN_URL_RE = re.compile(r"(?:https?://)?(?:www\.)?linkedin\.com/in/[^\s)>\]]+", re.IGNORECASE)
DNI_NIE_RE = re.compile(r"\b(?:[XYZ][\s-]?\d{7}[\s-]?[A-Z]|\d{8}[\s-]?[A-Z])\b", re.IGNORECASE)
ADDRESS_LINE_RE = re.compile(
    r"(?im)^.*?(?:\b(?:calle|avda\.?|avenida|plaza|paseo)\b|(?:^|[\s:])c/\s*(?!c\+\+|c#)[a-zA-ZáéíóúñÁÉÍÓÚÑ]{2,}).*?(?:\d{1,5}).*$"
)


def _replace_phone(match: re.Match[str]) -> str:
    raw = match.group(0).strip()
    if ISO_DATE_RE.match(raw) or SEMVER_RE.match(raw) or YEAR_SEQUENCE_RE.match(raw):
        return match.group(0)
    digits = re.sub(r"\D", "", raw)
    if 9 <= len(digits) <= 15:
        return "[TELEFONO_OCULTO]"
    return match.group(0)


_ACCENTED = "áàäâãéèëêíìïîóòöôõúùüûñç"


def _accent_pattern(word: str) -> str:
    """Regex que casa la palabra con o sin tildes (Pérez/Perez)."""
    out = []
    for ch in word:
        base = unicodedata.normalize("NFD", ch)[0].lower()
        variants = {base, *(a for a in _ACCENTED if unicodedata.normalize("NFD", a)[0] == base)}
        out.append("[" + "".join(re.escape(v) for v in variants) + "]" if len(variants) > 1 else re.escape(ch))
    return "".join(out)


def sanitize_profile_text(
    text: str,
    candidate_name: str = "",
    keep_city: str = "",
) -> str:
    """Oculta nombre, email, teléfono, dirección exacta y URL de LinkedIn.

    Mantiene ciudad/provincia, puesto/empresa actual y URLs de GitHub.
    """
    if not text:
        return ""

    cleaned = EMAIL_RE.sub("[EMAIL_OCULTO]", text)
    cleaned = LINKEDIN_URL_RE.sub("[LINKEDIN_OCULTO]", cleaned)
    cleaned = DNI_NIE_RE.sub("[ID_OCULTO]", cleaned)

    # Ocultar líneas de dirección postal conservando la ciudad si se indica
    def _replace_address(match: re.Match[str]) -> str:
        return f"[DIRECCION_OCULTA] ({keep_city})" if keep_city else "[DIRECCION_OCULTA]"

    cleaned = ADDRESS_LINE_RE.sub(_replace_address, cleaned)
    cleaned = PHONE_RE.sub(_replace_phone, cleaned)

    if candidate_name.strip():
        parts = candidate_name.split()
        # Nombre completo (espacios/saltos flexibles, con o sin tildes), "Apellido, Nombre", dos primeros
        # tokens y cada apellido de 4+ letras suelto
        patterns = [r"\s+".join(_accent_pattern(p) for p in parts)]
        if len(parts) >= 2:
            patterns.append(_accent_pattern(parts[-1]) + r",?\s+" + r"\s+".join(_accent_pattern(p) for p in parts[:-1]))
        if len(parts) >= 3:
            patterns.append(r"\s+".join(_accent_pattern(p) for p in parts[:2]))
        patterns += [_accent_pattern(p) for p in parts[1:] if len(p) >= 4]
        for pat in patterns:
            cleaned = re.sub(rf"(?<!\w){pat}(?!\w)", "[CANDIDATO]", cleaned, flags=re.IGNORECASE)

    cleaned = re.sub(r"(?i)fecha de nacimiento:\s*\d{2}/\d{2}/\d{4}", "[FECHA_NAC_OCULTA]", cleaned)

    return cleaned.strip()
