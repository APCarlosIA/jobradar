"""Generador de carta de presentación y CV adaptado en Markdown."""

from __future__ import annotations

from sqlalchemy.orm import Session

from jobradar.models import GeneratedDoc, Job
from jobradar.profile.builder import ProfileSummary, format_profile_sections
from jobradar.scoring.providers.base import LLMProvider, ProviderError, QuotaExhaustedError
from jobradar.scoring.scorer import get_or_create_usage

VALID_DOC_TYPES = ("cover_letter", "adapted_cv", "gap_plan")


def build_generation_prompt(job: Job, summary: ProfileSummary, doc_type: str) -> str:
    """Construye un prompt estricto prohibiendo inventar experiencia e inyectando gaps reales."""
    if doc_type == "cover_letter":
        task = "Redacta una carta de presentación breve, directa y profesional en Markdown (máx. 280 palabras)"
    elif doc_type == "adapted_cv":
        task = "Adapta el CV del candidato en formato Markdown destacando lo más relevante para esta oferta"
    else:
        task = (
            "Elabora un plan accionable en Markdown (máx. 350 palabras) para cerrar los gaps de esta oferta "
            "antes de aplicar y preparar la entrevista técnica (qué repasar, qué mini-demo o argumento preparar "
            "desde los proyectos reales del candidato y cómo responder honestamente a cada gap)"
        )

    profile_block = format_profile_sections(summary)
    reasons_text = "; ".join(job.reasons) if job.reasons else "No evaluado aún"
    risks_text = "; ".join(job.risks) if job.risks else "Ninguno detectado"
    gaps_text = ", ".join(job.skills_missing) if job.skills_missing else "Ninguno detectado"
    comp_text = job.comparison_sentence or "N/A"

    return (
        f"{task}.\n"
        "REGLA CRÍTICA DE VERACIDAD: Usa EXCLUSIVAMENTE hechos, tecnologías, títulos y proyectos "
        "que aparezcan literalmente en el perfil proporcionado. Está PROHIBIDO inventar experiencia, "
        "empresas, certificaciones o métricas no presentes en el perfil. Para cada gap detectado en la oferta, "
        "abórdalo con honestidad apoyándote en la base transferible real o proyectos propios sin fingir dominio.\n\n"
        f"PERFIL REAL ANONIMIZADO:\n"
        f"- Seniority: {summary.seniority}\n"
        f"- Puesto actual: {summary.current_role_company}\n"
        f"- Ubicación: {summary.location}\n"
        f"- Skills: {', '.join(summary.skills)}\n"
        f"- Proyectos / GitHub: {', '.join(summary.github_links) or 'N/A'}\n"
        f"- Contexto completo por secciones:\n{profile_block}\n\n"
        f"ANÁLISIS PREVIO DE ENCAJE Y GAPS PARA ESTA OFERTA:\n"
        f"- Comparación vs puesto actual: {comp_text}\n"
        f"- Fortalezas / razones: {reasons_text}\n"
        f"- Riesgos detectados: {risks_text}\n"
        f"- Skills que faltan (gaps): {gaps_text}\n\n"
        f"OFERTA OBJETIVO:\n"
        f"- Puesto: {job.title}\n"
        f"- Empresa: {job.company}\n"
        f"- Ubicación: {job.location} ({job.remote_type})\n"
        f"- Descripción:\n{(job.description or '')[:3500]}"
    )


def generate_document(
    db: Session,
    job: Job,
    doc_type: str,
    provider: LLMProvider,
    summary: ProfileSummary,
) -> GeneratedDoc:
    """Genera y guarda en SQLite un borrador (`cover_letter` o `adapted_cv`)."""
    if doc_type not in VALID_DOC_TYPES:
        raise ValueError(f"Tipo de documento no válido: {doc_type}")

    usage = get_or_create_usage(db, provider.name)
    prompt = build_generation_prompt(job, summary, doc_type)
    try:
        content_md = provider.generate_text(prompt).strip()
        usage.requests_count += 1
        usage.last_error = None
    except QuotaExhaustedError as exc:
        usage.requests_count += 1
        usage.last_error = str(exc)
        usage.quota_reset_info = exc.reset_info
        db.commit()
        raise
    except ProviderError as exc:
        usage.last_error = str(exc)
        db.commit()
        raise

    doc = GeneratedDoc(
        job_id=job.id,
        doc_type=doc_type,
        content_md=content_md,
        provider=provider.name,
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return doc
