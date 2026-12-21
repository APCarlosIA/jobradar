"""Construcción y caché de `profile/profile_summary.json`."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from pathlib import Path

from pydantic import BaseModel, Field

from jobradar.config import get_settings
from jobradar.profile.extractor import load_raw_profile
from jobradar.profile.preferences import Preferences, load_preferences
from jobradar.profile.sanitizer import sanitize_profile_text

logger = logging.getLogger(__name__)

SKILL_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("Python", re.compile(r"\bpython\b", re.I)),
    (
        "AI Agents",
        re.compile(
            r"\b(?:ai agents?|agentes?(?:\s+de\s+ia|\s+en\s+python|\s+conversacional(?:es)?|\s+faq)?|"
            r"soluciones\s+agénticas|flujos\s+agénticos|agentic)\b",
            re.I,
        ),
    ),
    ("MCP", re.compile(r"\b(?:mcp|model context protocol)\b", re.I)),
    ("RAG", re.compile(r"\b(?:rag|recuperación aumentada|generación aumentada)\b", re.I)),
    ("LLM", re.compile(r"\b(?:llms?|genai|openai|codex)\b", re.I)),
    ("OpenAI", re.compile(r"\b(?:openai|codex)\b", re.I)),
    ("Groq", re.compile(r"\bgroq\b", re.I)),
    ("FastAPI", re.compile(r"\bfastapi\b", re.I)),
    ("n8n", re.compile(r"\bn8n\w*\b", re.I)),
    ("Azure", re.compile(r"\bazure\b", re.I)),
    ("Power Platform", re.compile(r"\b(?:power platform|power apps|power automate)\b", re.I)),
    ("Copilot Studio", re.compile(r"\bcopilot studio\b", re.I)),
    ("TypeScript", re.compile(r"\btypescript\b", re.I)),
    ("JavaScript", re.compile(r"\bjavascript\b", re.I)),
    ("Angular", re.compile(r"\bangular\b", re.I)),
    ("Java", re.compile(r"\bjava\b", re.I)),
    ("SQL", re.compile(r"\bsql\b", re.I)),
    ("OCR", re.compile(r"\bocr\b", re.I)),
    ("Dataverse", re.compile(r"\bdataverse\b", re.I)),
    ("Docker", re.compile(r"\bdocker\b", re.I)),
    ("Git", re.compile(r"\bgit\b", re.I)),
    ("Fine-tuning", re.compile(r"\bfine[- ]tuning\b", re.I)),
    ("vLLM", re.compile(r"\bvllm\b", re.I)),
]


class ProfileSummary(BaseModel):
    """Resumen estructurado y anonimizado del perfil para puntuar ofertas."""

    profile_hash: str
    seniority: str = "Junior (~1 año de experiencia, Graduado en Ingeniería Informática)"
    current_role_company: str = "AI Engineer junior en Empresa Actual"
    location: str = "Valencia, España"
    skills: list[str] = Field(default_factory=list)
    interests: list[str] = Field(default_factory=list)
    project_evidences: list[str] = Field(default_factory=list)
    github_links: list[str] = Field(default_factory=list)
    cv_text: str = ""
    linkedin_text: str = ""
    projects_text: str = ""
    sanitized_context: str = ""


def format_profile_sections(
    summary: ProfileSummary,
    *,
    cv_limit: int = 4500,
    linkedin_limit: int = 2500,
    projects_limit: int = 2500,
    fallback_limit: int = 6000,
) -> str:
    """Formatea el contexto del perfil preservando CV, LinkedIn y Proyectos sin truncar secciones."""
    blocks: list[str] = []
    if summary.cv_text:
        blocks.append(f"### CV\n{summary.cv_text[:cv_limit]}")
    if summary.linkedin_text:
        blocks.append(f"### LinkedIn\n{summary.linkedin_text[:linkedin_limit]}")
    if summary.projects_text:
        blocks.append(f"### Proyectos personales\n{summary.projects_text[:projects_limit]}")
    if blocks:
        return "\n\n".join(blocks)
    return (summary.sanitized_context or "")[:fallback_limit]


def _extract_skills(combined_text: str) -> list[str]:
    found = [name for name, pattern in SKILL_PATTERNS if pattern.search(combined_text)]
    return found


def _extract_github_links(text: str) -> list[str]:
    return sorted(set(re.findall(r"https?://github\.com/[^\s)>\]]+", text, flags=re.IGNORECASE)))


def _extract_project_lines(projects_text: str) -> list[str]:
    lines = [ln.strip("-•* \t") for ln in projects_text.splitlines() if ln.strip()]
    return lines[:8]


def compute_profile_hash(sanitized_context: str, prefs: Preferences) -> str:
    payload = json.dumps(
        {
            "context": sanitized_context,
            "seniority": prefs.seniority,
            "salary": prefs.salary.model_dump(),
            "weights": prefs.weights.model_dump(),
            "target_roles": prefs.target_roles,
            "locations": prefs.locations.model_dump(),
            "technologies": prefs.technologies.model_dump(),
            "favorite_companies": prefs.favorite_companies,
            "dealbreakers": prefs.dealbreakers,
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def has_profile_text(profile_dir: Path | None = None) -> bool:
    """True si hay texto extraído (no solo ficheros) y, con anonimización activa, un nombre que redactar."""
    pdir = profile_dir or get_settings().profile_dir
    if not any(load_raw_profile(pdir).values()):
        return False
    anon = load_preferences(pdir).anonymize
    name = anon.candidate_name.strip()
    return not anon.enabled or (bool(name) and name != "Tu Nombre Completo")  # placeholder de la plantilla


def build_profile_summary(
    profile_dir: Path | None = None,
) -> ProfileSummary:
    """Genera y cachea `profile/profile_summary.json` a partir del perfil local."""
    settings = get_settings()
    pdir = profile_dir or settings.profile_dir
    pdir.mkdir(parents=True, exist_ok=True)

    prefs = load_preferences(pdir)
    raw = load_raw_profile(pdir)

    combined = "\n\n".join(
        part for part in (raw["cv"], raw["linkedin"], raw["projects"]) if part
    )
    if not combined:
        combined = (
            f"Puesto actual: {prefs.anonymize.keep_current_role}. "
            f"Ubicación: {prefs.anonymize.keep_city}. Sin CV ni proyectos cargados."
        )

    if prefs.anonymize.enabled:
        sanitized = sanitize_profile_text(
            combined,
            candidate_name=prefs.anonymize.candidate_name,
            keep_city=prefs.anonymize.keep_city,
        )
        sanitized_cv = sanitize_profile_text(
            raw["cv"],
            candidate_name=prefs.anonymize.candidate_name,
            keep_city=prefs.anonymize.keep_city,
        )
        sanitized_linkedin = sanitize_profile_text(
            raw["linkedin"],
            candidate_name=prefs.anonymize.candidate_name,
            keep_city=prefs.anonymize.keep_city,
        )
        sanitized_projects = sanitize_profile_text(
            raw["projects"],
            candidate_name=prefs.anonymize.candidate_name,
            keep_city=prefs.anonymize.keep_city,
        )
    else:
        sanitized = combined
        sanitized_cv = raw["cv"]
        sanitized_linkedin = raw["linkedin"]
        sanitized_projects = raw["projects"]

    phash = compute_profile_hash(sanitized, prefs)
    summary_path = pdir / "profile_summary.json"
    if summary_path.exists():
        try:
            cached = ProfileSummary.model_validate_json(summary_path.read_text(encoding="utf-8"))
            if cached.profile_hash == phash and (
                cached.cv_text or cached.linkedin_text or cached.projects_text or not (sanitized_cv or sanitized_linkedin or sanitized_projects)
            ):
                return cached
        except (ValueError, OSError) as exc:
            logger.warning("No se pudo leer caché de profile_summary.json, regenerando: %s", exc)

    summary = ProfileSummary(
        profile_hash=phash,
        seniority=prefs.seniority,
        current_role_company=prefs.anonymize.keep_current_role,
        location=prefs.anonymize.keep_city,
        skills=_extract_skills(sanitized),
        interests=prefs.technologies.want_more or ["AI Agents", "Python", "Fine-tuning", "LLM Inference"],
        project_evidences=_extract_project_lines(sanitized_projects),
        github_links=_extract_github_links(sanitized),
        cv_text=sanitized_cv,
        linkedin_text=sanitized_linkedin,
        projects_text=sanitized_projects,
        sanitized_context=sanitized,
    )

    summary_path.write_text(summary.model_dump_json(indent=2), encoding="utf-8")
    return summary
