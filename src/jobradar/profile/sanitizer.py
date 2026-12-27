"""Anonimización de PII antes de enviar datos del perfil a un modelo."""

from __future__ import annotations

import re
import unicodedata

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_SAME_LINE = r"[^\S\r\n\v\f\x85\u2028\u2029]"  # espacios, sin saltos de línea


def _spanish_phone(space: str, gap: str) -> re.Pattern[str]:
    """Teléfono español con sus nueve cifras justas, para no arrastrar el código postal o el año de al lado."""
    sep = rf"(?:{space}|[.\-‑–]){gap}"
    return re.compile(
        rf"(?<![\w+])\(?(?:\+|00{sep})34\)?{sep}[6-9](?:{sep}\d){{8}}(?!\w)"
        # 612 345 678, 612 34 56 78, 91 234 5678 y (91) 234 56 78
        rf"|(?<!\w)(?!\d{{3}}\.000\.000)(?:34)?(?:\(?[6-9]\d{{2}}\)?{sep}\d{{3}}{sep}\d{{3}}|\(?[6-9]\d{{2}}\)?(?:{sep}\d{{2}}){{3}}"
        rf"|\(?[6-9]\d\)?{sep}\d{{3}}{sep}\d{{2}}{sep}\d{{2}}(?!{sep}\d{{2}}(?!\d)))"
        r"(?!\w|[ \t]?(?:€|\$|(?i:euros?|eur|usd|d[oó]lares|pesos)\b))"
    )


def _digit_groups(space: str) -> re.Pattern[str]:
    sep = rf"(?:{space}|[.-])?"
    return re.compile(rf"(?<!\w)(?:\+\d{{1,3}}{sep})?(?:\(\d{{2,4}}\){sep})?\d{{2,4}}(?:{sep}\d{{2,4}}){{1,4}}(?!\w)")


# Prefijo, zona opcional entre paréntesis y hasta 15 cifras
_FOREIGN_PHONE_RE = re.compile(
    r"(?<![\w+])\(?\+(?!34)\d{1,3}\)?SEP(?:\(\d{1,4}\)SEP\d(?:SEP\d){4,10}|\d(?:SEP\d){7,11})(?!\w)".replace(
        "SEP", rf"(?:{_SAME_LINE}|[.\-‑–]){{0,2}}"
    )
)
# Lo reconocible va antes que las series de cifras, y cada línea antes que las partidas por un PDF:
# al revés, el final de un teléfono se une al código postal de al lado y el principio queda a la vista.
CLEAR_PHONES = [_spanish_phone(_SAME_LINE, "{0,2}"), _spanish_phone(r"\s", "?"), _FOREIGN_PHONE_RE]
DIGIT_GROUPS = [_digit_groups(_SAME_LINE), _digit_groups(r"\s")]
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SEMVER_RE = re.compile(r"^\d{1,3}\.\d{1,3}\.\d{1,3}$")
YEAR_SEQUENCE_RE = re.compile(r"^(?:(?:19|20)\d{2}[\s./-]+){1,4}(?:19|20)\d{2}$")
LINKEDIN_URL_RE = re.compile(r"(?:https?://)?(?:www\.)?linkedin\.com/in/[^\s)>\]]+", re.IGNORECASE)
DNI_NIE_RE = re.compile(
    r"\b(?:[XYZ][\s-]?\d{7}[\s-]?[A-Z]|\d{8}[\s-]?[A-Z]|[XYZ][\s-]?\d\.\d{3}\.\d{3}[\s-]?[A-Z]"
    # Con puntos y espacio, solo mayúscula: «12.345.678 y» es prosa
    r"|\d{1,2}\.\d{3}\.\d{3}(?:-?[A-Z]|[\s-]{1,3}(?-i:[A-Z])))\b",
    re.IGNORECASE,
)
ADDRESS_LINE_RE = re.compile(
    r"(?im)^.*?(?:\b(?:calle|avda\.?|avenida|plaza|paseo)\b|(?<![^\s:])c/\.?\s*(?!c\+\+|c#)[a-zA-ZáéíóúñÁÉÍÓÚÑ]{2,}).*?(?:\d{1,5}|\bs/n\b).*$"
)
_PARTICLE = r"(?:(?:de|del|la|las|los|el|els|les|do|da|dos|das|i|y)[ \t]+|[dl]['’])"
# Tipos de vía que también son palabras corrientes («Ronda de financiación 2024»): se exige la forma
# tipo + nombre + número, y si el tipo es ambiguo, nombre con mayúscula. Un año no cuenta como número.
_STREET_NAME = (
    r"[^\W\d_][\w'’.·-]*(?:[ \t,]+[^\W\d_][\w'’.·-]*){0,5}?[ \t,]*"
    r"(?i:(?:n[º°.]|n[uú]m(?:ero|\.)?|km\.?)[ \t]*)?"
)
_STREET_NUMBER = r"(?!(?:19|20)\d{2}\b)\d{1,4}(?:[ \t]?[A-JL-Za-jl-z](?<![Mm]))?(?![\w€%]|[ \t]*(?i:€|%|M€|mill))"
ADDRESS_SHAPE_RE = re.compile(
    r"(?m)^.*?(?<!\w)(?:"
    r"(?i:carrer|passeig|plaça|r[uú]a)[ \t]+"
    r"|(?i:camino|camí|ronda|traves[ií]a|travessera|carretera|ctra\.?|urbanizaci[oó]n|urb\.?)[ \t]+"
    rf"(?i:{_PARTICLE})*(?=[^\W\d_a-zà-ÿ])"
    rf"){_STREET_NAME}(?:(?i:s/n)\b|{_STREET_NUMBER}).*$"
)
# Estas vías salen a menudo en la experiencia («Zara Gran Vía 03/2019», «Av. Diagonal, 12 empleados»):
# su número tampoco puede ser una fecha ni una cantidad.
_PORTAL = (
    r"(?!(?:0?[1-9]|1[0-2])[/.–-](?:19|20)\d{2}\b)" + _STREET_NUMBER + r"(?![ \t]+(?i:de[ \t]+(?:enero|febrero|marzo|abril|mayo|junio|julio"
    r"|agosto|septiembre|octubre|noviembre|diciembre)\b|años|meses|semanas|días|horas|temporadas|turnos|personas|emplead|trabajador"
    r"|vendedor|client|usuarios|equipos|estrellas|tiendas|locales|proyectos|pedidos|paquetes|servicios))"
)
SHORT_STREET_RE = re.compile(
    r"(?m)^.*?(?<!\w)(?:(?i:av\.)(?=[ \t]+del?[ \t])[ \t]+"
    r"|(?:(?i:pasaje|passatge|pje\.?|glorieta|alameda|avinguda|avgda\.?|avd\.|pza\.?|plza\.?|pl\.|cl\.|pso\.?|pg\.?|p\.?[º°]\.?"
    r"|gran v[ií]a|ramblas?)"
    # «AV» también es audiovisual y «vía», una preposición
    r"|[Aa]v\.|Av|AV\.?(?=[ \t]+[^\W\d_a-zà-ÿ]{2})|(?i:v[ií]a)(?=[ \t]+(?i:augusta|laietana|layetana|complutense|carpetana|lusitana|j[uú]lia)))"
    rf"[ \t]+(?i:{_PARTICLE})*(?=[^\W\d_a-zà-ÿ])"
    rf"){_STREET_NAME}(?:(?i:s/n)\b|{_PORTAL}).*$"
)
# Vías que se escriben sin más nombre: «Gran Vía 12», «La Rambla, 45»
NAMELESS_STREET_RE = re.compile(
    r"(?m)^.*?(?<!\w)(?i:gran v[ií]a|ramblas?)[ \t,]+(?i:(?:n[º°.]|n[uú]m(?:ero|\.)?)[ \t]*)?"
    rf"{_PORTAL}.*$"
)
# Solo si hay una barra: 9 cifras desde 6-9, o prefijo internacional o 0. No empieza en una fecha.
SLASH_PHONE_RE = re.compile(
    r"(?<!\w)(?!(?:\d{1,2}/)?(?:0?[1-9]|1[0-2])/(?:19|20)\d{2}\b)(?=\+|\(?[06-9])(?=[\d\s().+-]{0,24}/)"
    r"(?:\+\d{1,3}[\s./-]?)?\(?\d{2,4}\)?(?:[\s./-]?\d{2,4}){1,4}(?!\w)"
)


def _replace_phone(match: re.Match[str]) -> str:
    raw = match.group(0).strip()
    if ISO_DATE_RE.match(raw) or SEMVER_RE.match(raw) or YEAR_SEQUENCE_RE.match(raw):
        return match.group(0)
    digits = re.sub(r"\D", "", raw)
    if 9 <= len(digits) <= 15:
        return "[TELEFONO_OCULTO]"
    return match.group(0)


def _replace_slash_phone(match: re.Match[str]) -> str:
    raw = match.group(0)
    digits = re.sub(r"\D", "", raw)
    is_national = digits[0] in "6789" and len(digits) == 9
    is_prefixed = (raw.startswith("+") or digits[0] == "0") and 9 <= len(digits) <= 15
    # Un grupo de 3+ cifras descarta fechas y cursos cortos (01/02/24-05/06/24)
    if (is_national or is_prefixed) and re.search(r"\d{3}", raw):
        return "[TELEFONO_OCULTO]"
    return raw


# Partes que unen el nombre, pero que solas no identifican a nadie
_NAME_PARTICLES = {  # fmt: skip
    "de", "del", "la", "las", "los", "y", "i", "e", "da", "das", "do", "dos", "di", "du", "van", "von", "der",
    "den", "ter", "ten", "el", "al", "bin", "ben", "san", "santa", "mac", "mc",
}
# shortcut: nombres que también son palabras corrientes, ampliar si una palabra normal desaparece del perfil
_COMMON_WORD_NAMES = {  # fmt: skip
    "alba", "amor", "angel", "angeles", "blanca", "blanco", "caballero", "cabello", "calvo", "campo", "campos",
    "carmen", "casas", "castillo", "clara", "concepcion", "consuelo", "corona", "cortes", "costa", "crespo", "cruz",
    "cuesta", "delgado", "dolores", "domingo", "duque", "esperanza", "flores", "franco", "fuente", "fuentes",
    "gallego", "gloria", "guerra", "guerrero", "heredia", "herrero", "hidalgo", "iglesias", "izquierdo", "leal",
    "leon", "llave", "lobo", "lozano", "luna", "macho", "marina", "marques", "mercedes", "merino", "mesa", "montes",
    "moreno", "nieves", "olmo", "pardo", "pascual", "pastor", "paz", "pilar", "pinto", "prado", "prieto", "reina",
    "rey", "reyes", "rico", "rios", "rivera", "rojo", "romero", "rosa", "rosario", "rubio", "salado", "salas",
    "santos", "seco", "serrano", "sierra", "soler", "torres", "valle", "vega", "vela", "victoria", "young", "king",
    "white", "brown", "green", "black", "cook", "baker", "grant", "price", "page", "mark", "will", "hunter",
    "summer", "hope", "grace", "faith", "wood", "hill", "stone", "long", "short", "best", "field", "banks", "bush",
    "rose",
}
_NAME_SEPARATOR = r"[\s,'’_-]+"
_GITHUB_URL = r"(?:https?://)?(?:www\.)?github\.com/\S+"


def _fold(text: str) -> str:
    """Minúsculas y sin tildes, letra a letra: conserva las posiciones del texto."""
    return "".join(unicodedata.normalize("NFD", ch)[0].lower()[0] for ch in text)


def _redact_name(text: str, name: str) -> str:
    """Oculta el nombre entero, varias partes seguidas o cada parte suelta, con o sin tildes.

    Una parte suelta en minúscula se respeta si tiene menos de 4 letras o es una palabra corriente.
    """
    words = [w for w in re.split(r"[\W_]+", _fold(name)) if w]
    if not words:
        return text
    parts = [w for w in words if len(w) > 1 and w not in _NAME_PARTICLES] or words
    links = [w for w in words if w not in parts]
    part = "(?:" + "|".join(sorted(map(re.escape, parts), key=len, reverse=True)) + ")"
    link = f"(?:(?:{'|'.join(map(re.escape, links))})\\.?{_NAME_SEPARATOR})*" if links else ""
    full = _NAME_SEPARATOR.join(re.escape(w) + (r"\.?" if len(w) == 1 else "") for w in words)
    pattern = re.compile(
        rf"(?P<github>{_GITHUB_URL})|(?<![^\W_])(?:{full}|{part}(?:{_NAME_SEPARATOR}{link}{part})*)(?![^\W_])"
    )

    out, last = [], 0
    for match in pattern.finditer(_fold(text)):
        found = match.group(0)
        original = text[match.start() : match.end()]
        is_weak = found in parts and (len(found) < 4 or found in _COMMON_WORD_NAMES)
        if match["github"] or (is_weak and original[0].islower()):
            continue
        out += [text[last : match.start()], "[CANDIDATO]"]
        last = match.end()
    return "".join([*out, text[last:]])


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

    # Un PDF puede traer las tildes como carácter aparte (NFD), que no casaría con nada de lo de abajo
    cleaned = EMAIL_RE.sub("[EMAIL_OCULTO]", unicodedata.normalize("NFC", text))
    cleaned = LINKEDIN_URL_RE.sub("[LINKEDIN_OCULTO]", cleaned)
    cleaned = DNI_NIE_RE.sub("[ID_OCULTO]", cleaned)

    # Ocultar líneas de dirección postal conservando la ciudad si se indica
    def _replace_address(match: re.Match[str]) -> str:
        return f"[DIRECCION_OCULTA] ({keep_city})" if keep_city else "[DIRECCION_OCULTA]"

    cleaned = ADDRESS_LINE_RE.sub(_replace_address, cleaned)
    cleaned = ADDRESS_SHAPE_RE.sub(_replace_address, cleaned)
    cleaned = SHORT_STREET_RE.sub(_replace_address, cleaned)
    cleaned = NAMELESS_STREET_RE.sub(_replace_address, cleaned)
    for pattern in CLEAR_PHONES:
        cleaned = pattern.sub("[TELEFONO_OCULTO]", cleaned)
    for pattern in DIGIT_GROUPS:
        cleaned = pattern.sub(_replace_phone, cleaned)
    cleaned = SLASH_PHONE_RE.sub(_replace_slash_phone, cleaned)

    cleaned = _redact_name(cleaned, unicodedata.normalize("NFC", candidate_name))

    cleaned = re.sub(r"(?i)fecha de nacimiento:\s*\d{2}/\d{2}/\d{4}", "[FECHA_NAC_OCULTA]", cleaned)

    return cleaned.strip()
