"""Detección determinista de tecnologías de la oferta atribuidas en borradores sin figurar en el perfil."""

from __future__ import annotations

import re

_TECH_CATALOG: tuple[str, ...] = (
    "C",
    "C++",
    "C#",
    ".NET",
    "Go",
    "R",
    "Rust",
    "Python",
    "Java",
    "JavaScript",
    "TypeScript",
    "Kotlin",
    "Swift",
    "Ruby",
    "PHP",
    "Scala",
    "Elixir",
    "FastAPI",
    "Django",
    "Flask",
    "Spring",
    "Spring Boot",
    "React",
    "Next.js",
    "Vue",
    "Angular",
    "Svelte",
    "Node.js",
    "Express",
    "NestJS",
    "GraphQL",
    "gRPC",
    "SQL",
    "PostgreSQL",
    "MySQL",
    "SQLite",
    "MongoDB",
    "Redis",
    "Elasticsearch",
    "DynamoDB",
    "Snowflake",
    "BigQuery",
    "Redshift",
    "Databricks",
    "Spark",
    "PySpark",
    "Kafka",
    "Airflow",
    "dbt",
    "Pandas",
    "Polars",
    "PyTorch",
    "TensorFlow",
    "Scikit-learn",
    "Hugging Face",
    "LangChain",
    "LangGraph",
    "LlamaIndex",
    "vLLM",
    "Ollama",
    "RAG",
    "MCP",
    "AWS",
    "GCP",
    "Azure",
    "Docker",
    "Kubernetes",
    "Terraform",
    "Ansible",
    "Helm",
    "GitHub Actions",
    "GitLab CI",
    "Jenkins",
    "Prometheus",
    "Grafana",
    "SAP",
    "Salesforce",
    "Power BI",
    "Tableau",
    "Looker",
    "Git",
    "Linux",
    "OpenAI",
    "Gemini",
    "Pinecone",
    "pytest",
)

_CASE_SENSITIVE_TERMS = frozenset({"C", "R", "Go"})
# También son palabras corrientes («express my interest», «piedra angular»): solo cuentan con mayúscula
_COMMON_WORDS = frozenset(
    {"Angular", "Azure", "Express", "Flask", "Helm", "Looker", "React", "Ruby", "Rust", "Scala", "Spark", "Spring", "Swift"}
)
_ALIASES: dict[str, tuple[str, ...]] = {
    "AWS": ("Amazon Web Services",),
    "GCP": ("Google Cloud",),
    "Go": ("Golang",),
    "JavaScript": ("JS",),
    "Kubernetes": ("K8s",),
    "Node.js": ("NodeJS",),
    "PostgreSQL": ("Postgres",),
    "React": ("ReactJS",),
    "Scikit-learn": ("sklearn",),
}
# Quien tiene lo segundo en el perfil también sabe lo primero
_IMPLIED_BY: dict[str, tuple[str, ...]] = {
    "Git": ("GitHub", "GitLab"),
    "Node.js": ("Node",),
    "SQL": ("PostgreSQL", "Postgres", "MySQL", "SQLite", "BigQuery"),
    "Spark": ("PySpark",),
}
_CANONICAL = {tech.lower(): tech for tech in _TECH_CATALOG} | {
    alias.lower(): tech for tech, aliases in _ALIASES.items() for alias in aliases
}
_SENTENCE_SPLIT_RE = re.compile(r"\n+|[!?;]+|\.(?=\s|$)")
_HONEST_DISCLAIMER_RE = re.compile(
    r"\b(?:"
    r"no\s+(?:tengo|poseo|dispongo\s+de)\s+(?:\w+\s+)?experiencia|"
    r"(?:me\s+falta|carezco\s+de)\s+experiencia|"
    r"(?:es|muy)\s+limitada|"
    r"(?:quiero|gustar[ií]a|ganas\s+de|dispuest[oa]\s+a)\s+aprender|"
    r"sin\s+experiencia|"
    r"no\s+cuento\s+con|"
    r"(?:no|nunca)\s+he\s+(?:trabajado|usado|utilizado|tocado)|"
    r"no\s+(?:domino|conozco)|"
    r"aprendiendo|"
    r"form[aá]ndome|"
    r"familiariz[aá]ndome|"
    r"por\s+aprender|"
    r"base\s+transferible|"
    r"(?:no|without|limited|lack)\s+(?:[\w-]+\s+)?experience|"
    r"(?:do\s+not|don['’]t)\s+have\s+(?:[\w-]+\s+){0,2}experience|"
    r"not\s+(?:yet\s+)?familiar\s+with|"
    r"(?:eager|keen|willing|excited|want|like)\s+to\s+learn|"
    r"(?:have\s+not|haven['’]t|have\s+never|never)\s+(?:yet\s+)?(?:used|worked)|"
    r"(?:currently|still)\s+learning"
    r")\b",
    re.IGNORECASE,
)


def _term_pattern(term: str, *, any_case: bool = False) -> re.Pattern[str]:
    left, right = r"(?<![\w+#.])", r"(?![\w+#])"
    if term.startswith("."):
        left = r"(?<!\w)"
    if term in _CASE_SENSITIVE_TERMS:  # «R&D», «C-level» y «Objective-C» no son R ni C
        left, right = r"(?<![\w+#.&-])", r"(?![\w+#&-])"
    exact_case = term in _CASE_SENSITIVE_TERMS or (term in _COMMON_WORDS and not any_case)
    names = "|".join(
        [re.escape(term) if exact_case else f"(?i:{re.escape(term)})"]
        + [f"(?i:{re.escape(alias)})" for alias in _ALIASES.get(term, ())]
    )
    return re.compile(f"{left}(?:{names}){right}")


# Una coma o una conjunción pueden cambiar de «no lo sé» a «sí lo he hecho»
_CLAUSE_SPLIT_RE = re.compile(
    r",\s+|\s+(?=(?:y|e|and|pero|sino|aunque|mientras|but|although|though|however)\b)", re.IGNORECASE
)
_LIST_FILLER_RE = re.compile(
    r"\b(?:y|e|o|u|ni|and|or|nor|en|con|de|in|with|tampoco|como|such|as|like|including)\b|[\W_]", re.IGNORECASE
)
_RELATIVE_RE = re.compile(
    r"(?:que|which|tecnolog[ií]as?\s+que|(?:en|con)\s+(?:el|la|los|las)\s+que|with\s+which)\b", re.IGNORECASE
)
# «no tengo experiencia (previa) EN …»: habla de lo que viene detrás, no de lo anterior
_HAS_OBJECT_RE = re.compile(r"\W*(?:\w+\s+)?(?:en|con|de|a|in|with|to)\b", re.IGNORECASE)


def _claimed_parts(sentence: str, patterns: list[re.Pattern[str]]) -> list[str]:
    """Trozos de la frase que afirman algo, sin las tecnologías que cubre un reconocimiento de carencia."""
    parts: list[str] = []
    last_is_list = False  # el último trozo solo nombra tecnologías: «Kubernetes y Helm, aprendiendo»
    covering = False  # el trozo anterior termina bajo una carencia, y una lista la prolonga
    for chunk in _CLAUSE_SPLIT_RE.split(sentence):
        rest = chunk
        for pat in patterns:
            rest = pat.sub("", rest)
        only_terms = not _LIST_FILLER_RE.sub("", rest)
        if only_terms and covering:
            continue
        found = _HONEST_DISCLAIMER_RE.search(chunk)
        if not found:
            if only_terms and parts:
                parts[-1] += f", {chunk}"
            else:
                parts.append(chunk)
                last_is_list = only_terms
            covering = False
            continue
        before, after = chunk[: found.start()], chunk[found.end() :]
        relative = _RELATIVE_RE.match(chunk)
        about_previous = relative or not (
            _HAS_OBJECT_RE.match(after) or any(pat.search(after) for pat in patterns)
        )
        if not about_previous:
            parts.append(before)
            last_is_list = False
        elif parts and (relative or last_is_list) and not any(pat.search(before) for pat in patterns):
            parts.pop()
        covering = True
    return parts


def _collect_candidates(job_text: str, skills_missing: list[str] | None) -> list[str]:
    seen: set[str] = set()
    candidates: list[str] = []

    for raw in skills_missing or ():
        term = _CANONICAL.get(raw.strip().lower(), raw.strip())
        if len(term) < 2 and term not in {"C", "R"}:
            continue
        key = term if term in _CASE_SENSITIVE_TERMS else term.lower()
        if key not in seen:
            seen.add(key)
            candidates.append(term)

    for tech in _TECH_CATALOG:
        key = tech if tech in _CASE_SENSITIVE_TERMS else tech.lower()
        if key in seen:
            continue
        if _term_pattern(tech).search(job_text):
            seen.add(key)
            candidates.append(tech)

    return candidates


def find_ungrounded_terms(
    doc_text: str,
    profile_text: str,
    job_text: str,
    skills_missing: list[str] | None = None,
) -> list[str]:
    """Devuelve tecnologías de la oferta afirmadas en `doc_text` que no figuran en `profile_text`."""
    if not doc_text.strip() or not profile_text.strip():
        return []

    # Subrayados de Markdown y rellenos largos: ocultarían un nombre o harían lenta la búsqueda
    doc_text = re.sub(r"(?:[^\S\n]|_)+", " ", doc_text)
    sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(doc_text) if s.strip()]
    if not sentences:
        return []

    candidates = [(term, _term_pattern(term)) for term in _collect_candidates(job_text, skills_missing)]
    patterns = [pat for _, pat in candidates]
    claims = [part for s in sentences for part in _claimed_parts(s, patterns)]

    flagged: list[str] = []
    for term, pat in candidates:
        known_by = (term, *_IMPLIED_BY.get(term, ()))
        if any(_term_pattern(name, any_case=True).search(profile_text) for name in known_by):
            continue
        if any(pat.search(part) for part in claims):
            flagged.append(term)

    return flagged
