"""Prefiltro barato por reglas antes de gastar cuota de IA."""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta, UTC
from typing import NamedTuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from jobradar.models import GeneratedDoc, Job
from jobradar.profile.preferences import GENDER_MARK_RE, Preferences, role_alternatives
from jobradar.profile.regions import city_aliases

TITLE_DOMAIN_RE = re.compile(
    r"\b(?:"
    r"ai|ia|artificial intelligence|inteligencia artificial|"
    r"genai|gen\s*ai|generative ai|ia generativa|"
    r"llm|llms|rag|mcp|model context protocol|"
    r"agent|agents|agente|agentes|agentic|ag[eé]ntic[oa]s?|multi[\s-]?agent|"
    r"machine learning|ml|mlops|nlp|deep learning|conversational ai|"
    r"copilot|copilot studio|power platform|power apps|power automate|"
    r"azure|n8n|make\.com|zapier|dify|flowise|botpress|voiceflow|"
    r"low[\s-]?code|no[\s-]?code|"
    r"context engineer|prompt engineer|ai automation|automatizaci[oó]n|automation"
    r")\b",
    flags=re.IGNORECASE,
)

TITLE_EXPLICIT_STRONG_RE = re.compile(
    r"\b(?:"
    r"ai|ia|artificial intelligence|inteligencia artificial|"
    r"genai|gen\s*ai|generative ai|ia generativa|"
    r"llm|llms|rag|mcp|model context protocol|"
    r"agentic|ag[eé]ntic[oa]s?|multi[\s-]?agent|"
    r"machine learning|ml|mlops|nlp|deep learning|conversational ai|"
    r"copilot|copilot studio|power platform|power apps|power automate|"
    r"azure|n8n|make\.com|zapier|dify|flowise|botpress|voiceflow|"
    r"low[\s-]?code|no[\s-]?code|context engineer|prompt engineer"
    r")\b",
    flags=re.IGNORECASE,
)

STRONG_DOMAIN_KEYWORDS_RE = re.compile(
    r"\b(?:"
    r"llm|llms|large language models?|rag|retrieval[\s-]augmented|"
    r"mcp|model context protocol|"
    r"ai agents?|agentes? de ia|agentes? ia|agentic|ag[eé]ntic[oa]s?|"
    r"autonomous agents?|voice agents?|multi[\s-]?agent|agent framework|agent platform|agentic workflows?|"
    r"langchain|langgraph|llamaindex|autogen|crewai|semantic kernel|pydantic[\s-]?ai|mastra|"
    r"openai agents?|claude agent|google adk|"
    r"vllm|fine[\s-]?tuning|fine tuning|lora|qlora|vector database|vector db|embeddings|"
    r"genai|gen\s*ai|generative ai|ia generativa|conversational ai|"
    r"copilot studio|microsoft copilot|m365 copilot|microsoft 365 copilot|"
    r"power platform|power automate|power apps|"
    r"azure openai|azure ai|azure ai foundry|ai foundry|microsoft foundry|azure ml|azure machine learning|"
    r"n8n|make\.com|zapier|dify|flowise|botpress|voiceflow|relevance ai|"
    r"low[\s-]?code|no[\s-]?code|prompt engineering|context engineering"
    r")\b",
    flags=re.IGNORECASE,
)

NON_AI_AGENT_TITLE_RE = re.compile(
    r"\b(?:contact center|call center|customer support|soporte operacional|sales agent|"
    r"travel agent|real estate agent|support agent|booking agent|service desk)\b",
    flags=re.IGNORECASE,
)

GENERIC_TECH_ROLE_RE = re.compile(
    r"\b(?:software engineer|backend engineer|back[\s-]?end|full[\s-]?stack|fullstack|"
    r"forward deployed|solutions engineer|solutions architect|technical architect|"
    r"founding engineer|platform engineer|cloud engineer|integration engineer|"
    r"consultor[a]?|consultant|developer|desarrollador[a]?|engineer|ingenier[oa])\b",
    flags=re.IGNORECASE,
)

CUSTOMER_FACING_TECH_TITLE_RE = re.compile(
    r"\b(?:forward deployed|solutions engineer|solutions architect|technical architect|"
    r"consultor[a]?|consultant)\b",
    flags=re.IGNORECASE,
)

UNRELATED_TECH_TITLE_RE = re.compile(
    r"\b(?:linux|ubuntu|kernel|silicon|telco|kafka|opensearch|elasticsearch|turso|"
    r"digital workplace|response ops|ads engine|payments|elevenmusic|medical software|"
    r"product platform|developer experience|engineering productivity|data infrastructure|"
    r"data pipeline|observability|growth|web developer|frontend|front[\s-]?end|"
    r"react|vue|angular|ios|android|mobile|blockchain|web3|crypto|magento|wordpress|"
    r"drupal|c\+\+|embedded|firmware|devops|sre|site reliability|security|secops|"
    r"devsecops|cybersecurity|safety engineer|it engineer|field engineer|support engineer|"
    r"qa\b|test engineer|analytics|bi developer|dynamics 365|gtm engineer|ecosystem engineer|"
    r"maas|public cloud|data engineer)\b",
    flags=re.IGNORECASE,
)

EXCLUDED_DEPT_TITLE_RE = re.compile(
    r"\b(?:sales|marketing|finance|legal|procurement|localization|growth)\b",
    flags=re.IGNORECASE,
)

EXCLUDED_TITLE_RE = re.compile(
    r"\b(?:account executive|sdr|bdr|marketer|brand designer|graphic designer|"
    r"product designer|ux designer|ui/ux|recruiter|talent acquisition|talent development|"
    r"talent partner|human resources|counsel|accountant|controller|finops|payroll|"
    r"customer service|customer success|customer support|customer value|service desk|help desk|helpdesk|"
    r"partner manager|partner delivery|partner enablement|account manager|client manager|"
    r"renewals manager|tender manager|webinar manager|program manager|project manager|"
    r"product manager|product specialist|revenue ops|segment owner|people analytics|"
    r"copywriter|content reviewer|proofreader|data annotation|technical mentor|"
    r"developer advocate|developer education|trainer|firearms|ammunition|"
    r"engineering manager|senior manager|manager,\s*solutions|manager,\s*deployment|"
    r"manager,\s*people|director|vice president|vp\b|svp\b|chief|cto|cio|ciso|head of|"
    r"staff\b|principal engineer|principal software|principal ml|principal infrastructure|"
    r"distinguished|quantitative analyst|"
    r"linux kernel|site reliability|\bsre\b|devops|devsecops|secops|cybersecurity|"
    r"security engineer|security operations|security research|android engineer|ios engineer|"
    r"mobile engineer|blockchain|magento|vue developer|c\+\+ developer|it engineer|"
    r"qa tester|qa automation|technical support engineer|field engineer)\b",
    flags=re.IGNORECASE,
)

EXCLUDED_LEVEL_RE = re.compile(
    r"\b(?:staff|principal|distinguished|directora?|vice president|s?vp|chief|c[efimopt]o|ciso|head of|"
    r"engineering manager|senior manager)\b",
    flags=re.IGNORECASE,
)
_DEALBREAKER_NEGATION_RE = re.compile(
    r"(?:\bsin\b|\bno\b|\bnot\b|\bwithout\b|\bzero\b|0%|\bcero\b)\s+(?:\w+\s+){0,2}$",
    flags=re.IGNORECASE,
)


def _matches_dealbreaker(term: str, full_text: str) -> bool:
    clean = term.strip()
    if not clean:
        return False
    pattern = re.compile(rf"\b{re.escape(clean)}\b", flags=re.IGNORECASE)
    for match in pattern.finditer(full_text):
        prefix = full_text[max(0, match.start() - 25) : match.start()]
        if _DEALBREAKER_NEGATION_RE.search(prefix):
            continue
        return True
    return False

NON_JOB_COMPANY_RE = re.compile(
    r"^(?:seeking work|closed:|hi\s+\w+,?|https?://|location:|freelance\b)",
    flags=re.IGNORECASE,
)

SPAIN_LOC_RE = re.compile(r"\b(?:spain|españa|espana)\b", flags=re.IGNORECASE)
OTHER_SPAIN_CITIES_RE = re.compile(
    r"\b(?:madrid|barcelona|bilbao|malaga|málaga|sevilla|zaragoza|coruña|vigo|valladolid)\b",
    flags=re.IGNORECASE,
)
EU_LOC_RE = re.compile(r"\b(?:eu|europe|europa|european|emea|european union|cet|cest)\b", flags=re.IGNORECASE)
# Solo para ubicaciones: en un título, UE suele ser Unreal Engine
UE_LOC_RE = re.compile(r"(?<!fuera de la )(?<!fuera de )(?<!\bno[ -])\b(?:ue|uni[oó]n europea)\b", flags=re.IGNORECASE)
EU_COUNTRIES_RE = re.compile(
    r"\b(?:spain|españa|espana|portugal|france|germany|italy|netherlands|belgium|ireland|"
    r"poland|sweden|denmark|finland|austria|czech|czechia|greece|hungary|romania|bulgaria|"
    r"croatia|slovakia|slovenia|estonia|latvia|lithuania|luxembourg|malta|cyprus|norway)\b",
    flags=re.IGNORECASE,
)
ATS_SOURCE_PREFIXES = (
    "greenhouse:",
    "lever:",
    "ashby:",
    "workable:",
    "recruitee:",
    "smartrecruiters:",
    "personio:",
)
GLOBAL_REMOTE_RE = re.compile(
    r"\b(?:worldwide|anywhere|global|anywhere in the world)\b", flags=re.IGNORECASE
)
GENERIC_REMOTE_VALUES = {"", "remote", "remote job", "remoto", "desconocida", "unknown"}
NON_EU_LOC_RE = re.compile(
    r"\b(?:us|usa|u\.s\.|u\.s\.a\.|united states|north america|canada|latam|latin america|apac|"
    r"australia|new zealand|oceania|india|asia|israel|uae|united arab emirates|brazil|mexico|"
    r"argentina|colombia|philippines|japan|singapore|uk|united kingdom|england|london|"
    r"san francisco|new york|nyc|palo alto|austin|seattle|boston|chicago|denver|california|texas)\b",
    flags=re.IGNORECASE,
)

BODY_NON_EU_RESTRICTION_RE = re.compile(
    r"(?:"
    r"headquarters:\s*(?:remote[\s,/;-]*(?:usa|us|u\.s\.|canada|uk|united states)"
    r"|(?:nyc|new york|san francisco|california|seattle|austin|boston|chicago)[^.\n]{0,60})"
    r"|\b(?:us|usa|u\.s\.|united states|canada|uk|united kingdom)\s+only\b"
    r"|\bmust\s+(?:reside|live|be\s+located|be\s+based)\s+in\s+(?:the\s+)?(?:us|u\.s\.|usa|united states|canada|uk|united kingdom)\b"
    r"|\bonly\s+(?:hiring|accepting\s+applicants|eligible)\s+in\s+(?:the\s+)?(?:us|u\.s\.|usa|united states|canada|uk|united kingdom)\b"
    r"|\bresiding\s+in\s+germany\b"
    r"|\bu\.s\.\s+job\s+applicant\s+privacy\s+notice\b"
    r")",
    flags=re.IGNORECASE,
)


def _has_non_eu_body_restriction(job: Job) -> bool:
    desc = job.description or ""
    if not desc:
        return False
    if not BODY_NON_EU_RESTRICTION_RE.search(desc):
        return False
    # Si el cuerpo menciona explícitamente elegibilidad en España, no bloquear
    return not SPAIN_LOC_RE.search(desc)


def _strip_accents(value: str) -> str:
    nfkd = unicodedata.normalize("NFKD", value)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


_PHRASES = (
    (re.compile(r"\b(back|front)[\s-]+end\b"), r"\1end"),
    (re.compile(r"\bfull[\s-]+stack\b"), "fullstack"),
    (re.compile(r"\be[\s-]commerce\b"), "ecommerce"),
    (re.compile(r"\bsite reliability\b"), "sre"),
    (re.compile(r"\b(?:inteligencia artificial|artificial intelligence)\b"), "ai"),
    (re.compile(r"\breal estate\b"), "inmobiliario"),
)
_WORD_RE = re.compile(r"[\w+#.]+")


def _stem(word: str) -> str:
    """Quita plural y género (`enfermeras` -> `enfermer`); las siglas y palabras cortas no se tocan."""
    if len(word) < 4:
        return word
    word = re.sub(r"(?<=[rlnd])es$|(?<!s)s$", "", word)
    return re.sub(r"[ao]$|(?<=nt)e$", "", word) if len(word) > 3 else word


# Equivalencias ES/EN de palabras frecuentes en títulos; lo que no está se compara tal cual
_CANONICAL = {
    _stem(word): canonical
    for canonical, words in {
        "engineer": "engineer ingeniero developer dev desarrollador programador programmer",
        "designer": "disenador",
        "graphic": "grafico",
        "nurse": "nurse enfermero",
        "manager": "gerente jefe jefa gestor",
        "project": "proyecto",
        "analyst": "analista",
        "scientist": "cientifico",
        "administrator": "administrador",
        "consultant": "consultor",
        "architect": "arquitecto",
        "accountant": "contable",
        "lawyer": "abogado",
        "teacher": "profesor",
        "agent": "agente",
        "technician": "tecnico",
        "sales": "sales ventas",
        "marketing": "mercadotecnia",
        "support": "soporte",
        "quality": "calidad",
        "security": "seguridad",
        "system": "sistemas",
        "network": "redes",
        "mobile": "movil",
        "automation": "automatizacion",
        "ai": "ia",
        "senior": "sr",
        "junior": "jr",
    }.items()
    for word in words.split()
}
_STOPWORDS = frozenset(["de", "del", "la", "el", "los", "las", "y", "e", "o", "a", "en", "para", "con", "of", "the", "and", "or", "in", "for", "with"])
_SENIORITY = frozenset(["senior", "junior", "mid", "ssr", "semisenior", "lead"])


def _canonical(raw: str) -> str:
    word = raw.rstrip(".")
    word = re.sub(r"(?<=\w)\.?js$", "", word)
    stem = _stem(word)
    return _CANONICAL.get(stem, stem)


def _normalize_title(text: str) -> str:
    """Minúsculas, sin tildes ni marcas de género; conserva la puntuación para las reglas de exclusión."""
    clean = GENDER_MARK_RE.sub("", _strip_accents(text or "").lower())
    for pattern, replacement in _PHRASES:
        clean = pattern.sub(replacement, clean)
    return clean


def _words(text: str) -> list[str]:
    found = (_canonical(raw) for raw in _WORD_RE.findall(text) if any(ch.isalnum() for ch in raw))
    return [word for word in found if word not in _STOPWORDS]


class _RoleVariant(NamedTuple):
    words: list[str]
    distinctive: set[str]
    is_ai: bool


def _role_variants(role: str) -> list[_RoleVariant]:
    """Palabras y palabras distintivas de cada alternativa separada por barras."""
    variants = []
    for alternative in role_alternatives(role):
        all_words = _words(_normalize_title(alternative))
        words = [w for w in all_words if w not in _SENIORITY] or all_words
        generic = _SENIORITY | {"engineer"} | ({"software"} if "engineer" in words else set())
        if words:
            variants.append(_RoleVariant(words, set(words) - generic, targets_ai([alternative])))
    # «Engineer / Data Analyst»: la parte genérica suelta casaría con cualquier título
    return [v for v in variants if v.distinctive] or variants


def _matching_variants(title: str, roles: list[str]) -> list[_RoleVariant]:
    title_words = _words(_normalize_title(title))

    def matches(variant: _RoleVariant) -> bool:
        if variant.distinctive:
            return variant.distinctive <= set(title_words)
        words, size = variant.words, len(variant.words)
        windows = (title_words[i : i + size] for i in range(len(title_words) - size + 1))
        return any(window in (words, words[::-1]) for window in windows)

    return [variant for role in roles for variant in _role_variants(role) if matches(variant)]


def matches_target_role(title: str, roles: list[str]) -> bool:
    """True si el título contiene las palabras distintivas de algún puesto (en español o inglés)."""
    return bool(_matching_variants(title, roles))


def targets_ai(roles: list[str]) -> bool:
    """Las reglas de IA solo se activan si la persona pide un puesto claramente de IA."""
    return any(TITLE_EXPLICIT_STRONG_RE.search(role) for role in roles)


def _mask_own_words(title: str, variants: list[_RoleVariant]) -> str:
    """Oculta las palabras propias de los puestos que casan, para que no cuenten como exclusión."""
    own_words: set[str] = set()
    for words, distinctive, _ in variants:
        own_words |= (distinctive - {"manager"}) or (set(words) - {"engineer", "software"})
    # Las palabras de IA no se ocultan: `principal ml` y similares deben seguir excluyendo
    own_words = {w for w in own_words if not TITLE_EXPLICIT_STRONG_RE.search(w)}
    if not own_words:
        return title
    # Un marcador y no un hueco: sin él, «Senior Product Manager» quedaría en «senior manager»
    return _WORD_RE.sub(lambda m: "x" if _canonical(m[0]) in own_words else m[0], _normalize_title(title))


def _ai_title_exclusion(title: str, variants: list[_RoleVariant]) -> str | None:
    checked = _mask_own_words(title, variants)
    if EXCLUDED_TITLE_RE.search(checked):
        return f"Rol o seniority fuera de objetivo en título: {title}"
    is_explicit_ai_tech = bool(TITLE_EXPLICIT_STRONG_RE.search(title) and GENERIC_TECH_ROLE_RE.search(title))
    if not is_explicit_ai_tech and EXCLUDED_DEPT_TITLE_RE.search(checked):
        return f"Rol o departamento fuera de objetivo en título: {title}"
    return None


def _is_pan_eu_remote(loc_lower: str, title_lower: str) -> bool:
    if EU_LOC_RE.search(loc_lower) or UE_LOC_RE.search(loc_lower):
        return True
    eu_countries = {m.lower() for m in EU_COUNTRIES_RE.findall(loc_lower)}
    if len(eu_countries) >= 3:
        return True
    return bool(EU_LOC_RE.search(title_lower) and eu_countries)


def _location_allowed(job: Job, prefs: Preferences) -> tuple[bool, str | None]:
    loc_lower = (job.location or "").strip().lower()
    loc_norm = _strip_accents(loc_lower)
    title_lower = (job.title or "").strip().lower()
    city_text = loc_norm
    # El nombre de la comunidad no es la ciudad «León»
    if job.remote_type != "remote" and not any("castilla" in city.lower() for city in prefs.locations.allowed_cities):
        city_text = loc_norm.replace("castilla y leon", "")
    in_allowed_city = any(
        _strip_accents(name.lower()) in city_text
        for city in prefs.locations.allowed_cities
        for name in city_aliases(city)
    )

    if job.remote_type == "remote":
        if in_allowed_city or SPAIN_LOC_RE.search(loc_lower):
            ok = prefs.locations.allow_remote_spain or prefs.locations.allow_remote_eu
            return (True, None) if ok else (False, f"Remoto España deshabilitado: {job.location}")
        if _is_pan_eu_remote(loc_lower, title_lower):
            if _has_non_eu_body_restriction(job):
                return False, "Restricción geográfica fuera de España/UE en la descripción"
            return (
                (True, None)
                if prefs.locations.allow_remote_eu
                else (False, f"Remoto UE deshabilitado: {job.location}")
            )
        if NON_EU_LOC_RE.search(loc_lower):
            return False, f"Ubicación fuera de España/UE: {job.location} ({job.remote_type})"
        if GLOBAL_REMOTE_RE.search(loc_lower) or loc_lower in GENERIC_REMOTE_VALUES:
            if not (prefs.locations.allow_remote_eu or prefs.locations.allow_remote_spain):
                return False, f"Ubicación/modalidad fuera de objetivo: {job.location} ({job.remote_type})"
            if _has_non_eu_body_restriction(job):
                return False, "Falso remoto global: restringido a EE. UU./Canadá/UK/Alemania en descripción"
            return True, None
        return False, f"Ubicación/modalidad fuera de objetivo: {job.location} ({job.remote_type})"

    if job.remote_type == "unknown":
        if in_allowed_city:
            return True, None
        if SPAIN_LOC_RE.search(loc_lower) and not OTHER_SPAIN_CITIES_RE.search(loc_lower):
            ok = prefs.locations.allow_remote_spain or prefs.locations.allow_remote_eu
            if ok and not _has_non_eu_body_restriction(job):
                return True, None
        if (
            _is_pan_eu_remote(loc_lower, title_lower)
            and not NON_EU_LOC_RE.search(loc_lower)
            and prefs.locations.allow_remote_eu
            and not _has_non_eu_body_restriction(job)
        ):
            return True, None
        return False, f"Ubicación/modalidad fuera de objetivo: {job.location} ({job.remote_type})"

    if prefs.locations.remote_min_preference.strip().lower() == "remote" and job.remote_type in ("onsite", "hybrid"):
        return False, f"Preferencia mínima remoto activo: descartada modalidad {job.remote_type}"

    if in_allowed_city:
        return True, None
    return False, f"Ubicación/modalidad fuera de objetivo: {job.location} ({job.remote_type})"


def _strip_company_mentions(text: str, company: str) -> str:
    """Elimina menciones del nombre de empresa para evitar falsos positivos por boilerplate."""
    clean_comp = (company or "").strip()
    if len(clean_comp) < 2:
        return text
    pattern = re.compile(rf"\b{re.escape(clean_comp)}\b", flags=re.IGNORECASE)
    return pattern.sub(" ", text)


def _distinct_strong_matches(text: str) -> set[str]:
    """Devuelve coincidencias normalizadas y distintas de `STRONG_DOMAIN_KEYWORDS_RE`."""
    matches: set[str] = set()
    for raw in STRONG_DOMAIN_KEYWORDS_RE.findall(text):
        norm = re.sub(r"[\s-]+", " ", raw.strip().lower())
        if norm.endswith("s") and norm not in ("power apps", "embeddings", "mcp servers"):
            norm = norm[:-1]
        matches.add(norm)
    return matches


def _has_relevant_keywords(job: Job) -> bool:
    title = (job.title or "").strip()
    desc = job.description or ""
    cleaned_desc = _strip_company_mentions(desc, job.company or "")

    if TITLE_DOMAIN_RE.search(title):
        if NON_AI_AGENT_TITLE_RE.search(title) and not TITLE_EXPLICIT_STRONG_RE.search(title):
            return False
        if TITLE_EXPLICIT_STRONG_RE.search(title):
            return True
        # El título solo menciona "agent(s)/agente(s)" o "automation/automatización":
        # exigir respaldo técnico de dominio en la descripción (sin contar boilerplate de empresa)
        return len(_distinct_strong_matches(cleaned_desc)) >= 1

    # Título sin mención explícita del dominio: rechazar especialidades ajenas
    if UNRELATED_TECH_TITLE_RE.search(title):
        return False
    if not GENERIC_TECH_ROLE_RE.search(title):
        return False

    strong_hits = _distinct_strong_matches(cleaned_desc)
    if CUSTOMER_FACING_TECH_TITLE_RE.search(title):
        return len(strong_hits) >= 1
    return len(strong_hits) >= 2


def _is_too_old(job: Job, max_age_days: int | None, now: datetime | None = None) -> tuple[bool, int | None]:
    """Comprueba si la oferta supera la antigüedad máxima permitida en días."""
    if not max_age_days or max_age_days <= 0:
        return False, None
    ref = job.posted_at or job.fetched_at
    if ref is None:
        return False, None
    ref_utc = ref.astimezone(UTC) if ref.tzinfo else ref.replace(tzinfo=UTC)
    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    age = current - ref_utc
    if age > timedelta(days=max_age_days):
        return True, age.days
    return False, age.days


def _effective_max_age_days(job: Job, prefs: Preferences) -> int | None:
    if prefs.max_age_days is None:
        return None
    if (job.source or "").startswith(ATS_SOURCE_PREFIXES):
        return prefs.ats_max_age_days
    return prefs.max_age_days


def evaluate_prefilter(job: Job, prefs: Preferences) -> tuple[bool, str | None]:
    """Evalúa si una oferta pasa el filtro de reglas. Devuelve `(pasa, motivo_rechazo)`."""
    if job.source == "manual":
        return True, None

    company_clean = (job.company or "").strip()
    title_clean = (job.title or "").strip()
    if NON_JOB_COMPANY_RE.search(company_clean) or title_clean.lower() in ("full-time", "part-time", "contract"):
        return False, f"Entrada no válida como oferta de empleo: {company_clean} | {title_clean}"

    max_days = _effective_max_age_days(job, prefs)
    too_old, age_days = _is_too_old(job, max_days)
    if too_old:
        return False, f"Oferta demasiado antigua ({age_days} días > máx. {max_days} días)"

    company_lower = company_clean.lower()
    if any(b.lower() in company_lower for b in prefs.blacklist_companies):
        return False, "Empresa en lista negra (blacklist)"

    full_text = f"{job.title} {job.company} {job.location} {job.description}".lower()
    for db_term in prefs.dealbreakers:
        if _matches_dealbreaker(db_term, full_text):
            return False, f"Dealbreaker detectado: {db_term}"

    loc_ok, loc_reason = _location_allowed(job, prefs)
    if not loc_ok:
        return False, loc_reason

    roles = [role for role in prefs.target_roles if _role_variants(role)]
    if not roles:
        return True, None

    ai_rules = targets_ai(roles)
    matching = _matching_variants(title_clean, roles)
    ai_variants = [v for v in matching if v.is_ai]
    other_variants = [v for v in matching if not v.is_ai]

    # La lista completa de exclusiones es de quien busca IA; al resto solo le afecta el nivel de mando
    if other_variants and not EXCLUDED_LEVEL_RE.search(_mask_own_words(title_clean, other_variants)):
        return True, None
    if ai_variants or (ai_rules and _has_relevant_keywords(job)):
        exclusion = _ai_title_exclusion(title_clean, ai_variants)
        return (False, exclusion) if exclusion else (True, None)
    if other_variants:
        return False, f"Nivel de mando o seniority fuera de objetivo en título: {title_clean}"
    suffix = " ni con las palabras clave de IA" if ai_rules else ""
    return False, f"No coincide con tus puestos objetivo{suffix}"


# En `score_hash`: la nota es de un texto o salario que la oferta ya no tiene
STALE_SCORE = "obsoleta"


def has_follow_up(job: Job, has_docs: bool) -> bool:
    """Lo que la persona ya ha gestionado no se mueve."""
    return job.kanban_status != "nueva" or bool(job.notes.strip()) or has_docs


def run_prefilter(db: Session, prefs: Preferences, recheck_existing: bool = False) -> tuple[int, int]:
    """Aplica el prefiltro a ofertas `pending_prefilter` (o reevalúa históricas si `recheck_existing`).

    Devuelve cuántas ofertas quedan listas para puntuar y cuántas pasan a filtradas.
    """
    if recheck_existing:
        candidates = db.scalars(select(Job)).all()
    else:
        candidates = db.scalars(select(Job).where(Job.scoring_status == "pending_prefilter")).all()

    with_docs = set(db.scalars(select(GeneratedDoc.job_id)))
    passed_count = 0
    filtered_count = 0

    for job in candidates:
        if job.scoring_status != "pending_prefilter":
            if job.source == "manual" or job.source.startswith("fixture:"):
                continue
            if has_follow_up(job, job.id in with_docs):
                continue

        ok, reason = evaluate_prefilter(job, prefs)
        if ok:
            # Solo transita desde estados del prefiltro: no pisar `pending_score` re-encolado ni `score_failed`
            if job.scoring_status in ("pending_prefilter", "filtered_out"):
                current = job.score_total is not None and job.score_hash != STALE_SCORE
                job.scoring_status = "scored" if current else "pending_score"
                passed_count += job.scoring_status == "pending_score"
            job.prefilter_reason = None
        else:
            filtered_count += job.scoring_status != "filtered_out"
            job.scoring_status = "filtered_out"
            job.prefilter_reason = reason

    db.commit()
    return passed_count, filtered_count


_LAST_PREFILTER_HASH: dict[str, str] = {}


def compute_prefilter_prefs_hash(prefs: Preferences) -> str:
    """Hash determinista de las preferencias que afectan al prefiltro."""
    import hashlib
    import json

    payload = {
        "target_roles": sorted(prefs.target_roles),
        "locations": prefs.locations.model_dump(),
        "blacklist_companies": sorted(prefs.blacklist_companies),
        "dealbreakers": sorted(prefs.dealbreakers),
        "max_age_days": prefs.max_age_days,
        "ats_max_age_days": prefs.ats_max_age_days,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def run_prefilter_if_needed(db: Session, prefs: Preferences) -> tuple[int, int]:
    """Reevalúa ofertas históricas solo si cambiaron las preferencias; si no, solo `pending_prefilter`."""
    bind = db.get_bind()
    db_key = str(getattr(bind, "url", "default"))
    phash = compute_prefilter_prefs_hash(prefs)
    recheck = _LAST_PREFILTER_HASH.get(db_key) != phash
    res = run_prefilter(db, prefs, recheck_existing=recheck)
    _LAST_PREFILTER_HASH[db_key] = phash
    return res
