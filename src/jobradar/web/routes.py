"""Rutas HTTP y HTMX de Job Radar."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, UTC
import hashlib
from io import BytesIO
import json
import math
from pathlib import Path
import re
import threading
from collections import Counter
from urllib.parse import quote_plus, urlencode

import yaml
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pypdf import PdfReader
from sqlalchemy import desc, func, literal_column, or_, select, text, update
from sqlalchemy.orm import Session, defer

from jobradar.analytics import build_market_report, render_market_markdown
from jobradar.config import ENV_FILE, get_settings
from jobradar.db import get_db
from jobradar.fixtures_loader import FIXTURE_SOURCE_PREFIX
from jobradar.generation.grounding import find_ungrounded_terms
from jobradar.generation.projects import (
    complete_project_proposal,
    count_matching_jobs_for_gaps,
    generate_project_proposals,
    get_top_jobs_and_gaps,
)
from jobradar.generation.writer import VALID_DOC_TYPES, generate_document
from jobradar.ingestion.dedup import ingest_jobs
from jobradar.models import KANBAN_STATES, PROJECT_STATUSES, GeneratedDoc, Job, LlmUsage, ProjectProposal, SourceRun, SubScoresSchema
from jobradar.profile.builder import build_profile_summary, has_profile_text
from jobradar.profile.extractor import UnreadableCvError, extract_pdf_text, load_raw_profile
from jobradar.profile.preferences import (
    AnonymizeConfig,
    LocationsConfig,
    Preferences,
    SalaryConfig,
    TechnologiesConfig,
    WeightsConfig,
    has_configured_profile,
    load_preferences,
    save_preferences,
)
from jobradar.scoring.prefilter import run_prefilter, run_prefilter_if_needed, evaluate_prefilter, has_follow_up, STALE_SCORE
from jobradar.scoring.providers import configured_providers, default_provider_name, get_provider, is_default_configured, provider_label
from jobradar.scoring.providers.base import ProviderError
from jobradar.scoring.scorer import (
    explain_weighted_score,
    recalculate_stored_scores_if_needed,
    score_pending_jobs,
)
from jobradar.sources.base import parse_salary
from jobradar.sources.manual import build_manual_job
from jobradar.web.ai_settings import (
    check_adzuna,
    hidden_by_system,
    save_ai_settings,
    save_source_keys,
    values_from_form,
)
from jobradar.web.refresh_manager import pipeline_lock, refresh_manager

router = APIRouter()

_NO_PROFILE_MSG = (
    "Configura tu perfil en /profile (texto de CV, LinkedIn o proyectos y tu nombre a ocultar) "
    "antes de puntuar o generar documentos."
)


def _require_profile_text() -> None:
    """Evita enviar al LLM un perfil vacío o de relleno (veracidad de cartas/CV)."""
    try:
        has_text = has_profile_text()
    except UnreadableCvError as exc:
        raise ProviderError(str(exc)) from None
    if not has_text:
        raise ProviderError(_NO_PROFILE_MSG)


_FTS_TOKEN_RE = re.compile(r"[^\W_]+", flags=re.UNICODE)


def _build_fts5_query(raw_query: str) -> str | None:
    """Convierte una búsqueda alfanumérica en consulta FTS5 por prefijo segura; devuelve None si requiere ILIKE."""
    cleaned = raw_query.strip()
    if not cleaned:
        return None
    # Si contiene símbolos especiales (ej. C++, C#, .NET) usar ILIKE para no perder coincidencias
    if re.search(r"[^\w\s]", cleaned, flags=re.UNICODE):
        return None
    tokens = _FTS_TOKEN_RE.findall(cleaned)
    if not tokens:
        return None
    return " ".join(f'"{tok}"*' for tok in tokens)


_CRITERIA = {
    "encaje_tecnico": "Encaje con tu experiencia",
    "codigo_agentes": "Trabajo que quieres",
    "salario_vs_actual": "Salario",
    "remoto_flexibilidad": "Remoto",
    "crecimiento_producto": "Empresa y futuro",
}


def _cap_reason(causes: list[str]) -> str:
    """Explica en una frase los topes que bajaron la nota."""
    low = [f"«{_CRITERIA[c]}»" for c in causes if c in _CRITERIA]
    parts = [f"{' y '.join(low)} no {'llega' if len(low) == 1 else 'llegan'} al mínimo"] if low else []
    if "verdict" in causes:
        parts.append("la IA aconseja descartarla")
    return " y ".join(parts)


def _query_filtered_jobs(
    db: Session,
    q: str = "",
    source: str = "",
    location: str = "",
    remote_type: str = "",
    min_score: str = "",
    kanban_status: str = "",
    verdict: str = "",
    include_filtered: str = "",
    max_days: str = "30",
    sort: str = "score",
    page: int = 1,
    per_page: int = 50,
) -> tuple[list[Job], int]:
    stmt = select(Job)
    if include_filtered.strip() != "1":
        stmt = stmt.where(
            or_(
                Job.scoring_status != "filtered_out",
                Job.kanban_status.in_(("interesante", "aplicada", "entrevista")),
            )
        )
    if q.strip():
        fts_query = _build_fts5_query(q)
        bind = db.get_bind()
        is_sqlite = str(getattr(bind, "url", "")).startswith("sqlite")
        if is_sqlite and fts_query is not None:
            fts_subq = (
                select(literal_column("rowid"))
                .select_from(text("jobs_fts"))
                .where(text("jobs_fts MATCH :fts_q"))
                .params(fts_q=fts_query)
            )
            stmt = stmt.where(Job.id.in_(fts_subq))
        else:
            like = f"%{q.strip()}%"
            stmt = stmt.where(
                or_(Job.title.ilike(like), Job.company.ilike(like), Job.description.ilike(like))
            )
    if source.strip():
        stmt = stmt.where(Job.source.ilike(f"%{source.strip()}%"))
    if location.strip():
        stmt = stmt.where(Job.location.ilike(f"%{location.strip()}%"))
    if remote_type.strip():
        stmt = stmt.where(Job.remote_type == remote_type.strip())
    if kanban_status.strip():
        stmt = stmt.where(Job.kanban_status == kanban_status.strip())
    if verdict.strip():
        stmt = stmt.where(Job.verdict == verdict.strip())
    if min_score.strip():
        try:
            threshold = float(min_score)
            stmt = stmt.where(Job.score_total >= threshold)
        except ValueError:
            pass
    max_days_clean = max_days.strip().lower()
    if max_days_clean and max_days_clean != "all":
        try:
            days = int(max_days_clean)
            if days > 0:
                cutoff = (datetime.now(UTC) - timedelta(days=days)).replace(tzinfo=None)
                stmt = stmt.where(
                    or_(
                        (Job.posted_at.is_not(None)) & (Job.posted_at >= cutoff),
                        (Job.posted_at.is_(None)) & (Job.fetched_at >= cutoff),
                    )
                )
        except ValueError:
            pass

    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0

    sort_clean = sort.strip().lower()
    if sort_clean == "recent":
        stmt = stmt.order_by(desc(func.coalesce(Job.posted_at, Job.fetched_at)), desc(Job.score_total))
    elif sort_clean == "salary":
        stmt = stmt.order_by(desc(func.coalesce(Job.salary_max, Job.salary_min)), desc(Job.score_total))
    else:
        stmt = stmt.order_by(desc(Job.score_total), desc(Job.fetched_at))

    safe_per_page = max(1, min(200, per_page))
    total_pages = max(1, math.ceil(total / safe_per_page)) if total else 1
    safe_page = max(1, min(page, total_pages))
    stmt = stmt.options(defer(Job.description), defer(Job.notes)).limit(safe_per_page).offset(
        (safe_page - 1) * safe_per_page
    )
    return list(db.scalars(stmt).all()), int(total)


def _pagination_context(filters: dict[str, str], total: int, page: int, per_page: int) -> dict:
    safe_per_page = max(1, min(200, per_page))
    total_pages = max(1, math.ceil(total / safe_per_page)) if total else 1
    safe_page = max(1, min(page, total_pages))

    def _page_qs(target_page: int) -> str:
        params = {k: v for k, v in filters.items() if v}
        params["page"] = str(target_page)
        params["per_page"] = str(safe_per_page)
        return urlencode(params)

    return {
        "page": safe_page,
        "per_page": safe_per_page,
        "total_pages": total_pages,
        "prev_qs": _page_qs(safe_page - 1) if safe_page > 1 else None,
        "next_qs": _page_qs(safe_page + 1) if safe_page < total_pages else None,
    }


def _list_url(filters: dict[str, str], page: int, per_page: int) -> str:
    """URL de la lista con los filtros activos, para poder volver a ella desde una oferta."""
    defaults = {"max_days": "30", "sort": "score"}
    params = {k: v for k, v in filters.items() if v and v != defaults.get(k)}
    if page > 1:
        params["page"] = str(page)
    if per_page != 50:
        params["per_page"] = str(per_page)
    return f"/?{urlencode(params)}" if params else "/"


def explain_empty_list(db: Session, prefs) -> list[tuple[str, str]]:
    """Causas probables de una lista sin ofertas, cada una con la página donde se arregla."""
    settings = get_settings()
    reasons: list[tuple[str, str]] = []
    if not (settings.adzuna_app_id and settings.adzuna_app_key):
        reasons.append(("Falta la clave gratuita de Adzuna: sin ella casi todas las ofertas son de puestos tecnológicos.", "/ai"))
    if prefs.locations.remote_min_preference != "remote" and not prefs.locations.allowed_cities:
        reasons.append(("No hay ninguna ciudad: las ofertas presenciales o híbridas se descartan.", "/profile"))
    discarded = db.scalars(select(Job.prefilter_reason).where(Job.scoring_status == "filtered_out")).all()
    if discarded:
        causes = Counter(re.split(r":| \(", reason)[0] for reason in discarded if reason).most_common(3)
        detail = "; ".join(f"{cause} ({count})" for cause, count in causes)
        noun = "oferta descartada" if len(discarded) == 1 else "ofertas descartadas"
        reasons.append((f"{len(discarded)} {noun} por tus condiciones: {detail}.", "/profile"))
    return reasons


def _empty_list_context(db: Session, jobs: list[Job]) -> dict:
    if jobs:
        return {}
    try:
        prefs = load_preferences()
    except Exception:  # preferences.yaml ilegible: ya se avisa aparte
        return {}
    return {"empty_reasons": explain_empty_list(db, prefs)}


def _baremo_context(jobs: list[Job]) -> dict:
    """Pesos del baremo y desglose de la nota de cada oferta (solo lectura)."""
    try:
        prefs = load_preferences()
    except (OSError, ValueError, yaml.YAMLError):
        return {"criteria": [], "criteria_labels": _CRITERIA, "breakdowns": {}, "scores_outdated": False, "prefs_error": True}

    breakdowns: dict[int, dict] = {}
    outdated = False
    for job in jobs:
        if job.score_total is None:
            continue
        try:
            sub = SubScoresSchema.model_validate(job.subscores)
        except ValueError:
            continue
        raw, total, causes = explain_weighted_score(
            sub, prefs.weights, job.verdict, job.company, prefs.favorite_companies
        )
        # La nota guardada solo se recalcula al puntuar: con otros pesos, el tope mostrado sería falso.
        current = abs(total - job.score_total) < 0.1
        if not current and not job.source.startswith("fixture:"):
            outdated = True
        breakdowns[job.id] = {
            "sub": sub.model_dump(),
            "raw": raw,
            "favorite_bonus": current and total > raw,  # el bono solo existe si no hay topes
            "cap_reason": _cap_reason(causes) if current and round(raw) > round(total) else "",
        }
    weights = prefs.weights.model_dump()
    return {
        "criteria": [(key, label, weights[key]) for key, label in _CRITERIA.items() if weights[key] > 0],
        "criteria_labels": _CRITERIA,
        "breakdowns": breakdowns,
        "scores_outdated": outdated,
        "prefs_error": False,
    }


def _get_status_context(db: Session) -> dict:
    # Último resultado de cada fuente en la última búsqueda: ni fallos ya resueltos ni fuentes desactivadas
    latest_runs = select(func.max(SourceRun.id)).group_by(SourceRun.source_name)
    runs = db.scalars(select(SourceRun).where(SourceRun.id.in_(latest_runs)).order_by(desc(SourceRun.id))).all()
    recent_runs = [r for r in runs if runs[0].started_at - r.started_at < timedelta(hours=1)]
    today = datetime.now(UTC).strftime("%Y-%m-%d")
    usages = list(db.scalars(select(LlmUsage).where(LlmUsage.usage_date == today)).all())
    pending_count = (
        db.scalar(select(func.count(Job.id)).where(Job.scoring_status == "pending_score")) or 0
    )
    # El filtro busca por texto contenido: el prefijo solo cubre todas las de ejemplo
    sources = db.scalars(select(Job.source).distinct()).all()
    sources_list = sorted({FIXTURE_SOURCE_PREFIX if s.startswith(FIXTURE_SOURCE_PREFIX) else s for s in sources if s})
    return {
        "recent_runs": recent_runs,
        "usages": usages,
        "pending_count": pending_count,
        "sources_list": sources_list,
        "kanban_states": KANBAN_STATES,
        "default_provider": default_provider_name(),
        "refresh_state": refresh_manager.get_state(),
        "needs_onboarding": not has_configured_profile(),
    }


@router.get("/health")
def health() -> dict[str, str]:
    """Comprobación de salud del servidor."""
    return {"status": "ok"}


@router.get("/", response_class=HTMLResponse)
def dashboard(
    request: Request,
    q: str = "",
    source: str = "",
    location: str = "",
    remote_type: str = "",
    min_score: str = "",
    kanban_status: str = "",
    verdict: str = "",
    include_filtered: str = "",
    max_days: str = "30",
    sort: str = "score",
    page: int = 1,
    per_page: int = 50,
    msg: str = "",
    db: Session = Depends(get_db),
) -> HTMLResponse:
    jobs, total = _query_filtered_jobs(
        db,
        q,
        source,
        location,
        remote_type,
        min_score,
        kanban_status,
        verdict,
        include_filtered,
        max_days,
        sort,
        page,
        per_page,
    )
    filters = {
        "q": q,
        "source": source,
        "location": location,
        "remote_type": remote_type,
        "min_score": min_score,
        "kanban_status": kanban_status,
        "verdict": verdict,
        "include_filtered": include_filtered,
        "max_days": max_days,
        "sort": sort,
    }
    ctx = _get_status_context(db)
    ctx.update(
        {
            "jobs": jobs,
            "total_jobs": total,
            "banner_message": msg or None,
            "filters": filters,
            **_pagination_context(filters, total, page, per_page),
            **_baremo_context(jobs),
            **_empty_list_context(db, jobs),
        }
    )
    return request.app.state.templates.TemplateResponse(request, "dashboard.html", ctx)


@router.get("/jobs/partial", response_class=HTMLResponse)
def jobs_partial(
    request: Request,
    q: str = "",
    source: str = "",
    location: str = "",
    remote_type: str = "",
    min_score: str = "",
    kanban_status: str = "",
    verdict: str = "",
    include_filtered: str = "",
    max_days: str = "30",
    sort: str = "score",
    page: int = 1,
    per_page: int = 50,
    db: Session = Depends(get_db),
) -> HTMLResponse:
    jobs, total = _query_filtered_jobs(
        db,
        q,
        source,
        location,
        remote_type,
        min_score,
        kanban_status,
        verdict,
        include_filtered,
        max_days,
        sort,
        page,
        per_page,
    )
    filters = {
        "q": q,
        "source": source,
        "location": location,
        "remote_type": remote_type,
        "min_score": min_score,
        "kanban_status": kanban_status,
        "verdict": verdict,
        "include_filtered": include_filtered,
        "max_days": max_days,
        "sort": sort,
    }
    pagination = _pagination_context(filters, total, page, per_page)
    return request.app.state.templates.TemplateResponse(
        request,
        "partials/job_list.html",
        {
            "jobs": jobs,
            "total_jobs": total,
            "kanban_states": KANBAN_STATES,
            "filters": filters,
            "is_partial": True,
            **pagination,
            **_baremo_context(jobs),
            **_empty_list_context(db, jobs),
        },
        headers={"HX-Replace-Url": _list_url(filters, pagination["page"], pagination["per_page"])},
    )


@router.post("/actions/refresh", response_model=None)
def action_refresh(request: Request) -> HTMLResponse | RedirectResponse:
    started = refresh_manager.start()
    state = refresh_manager.get_state()
    if request.headers.get("HX-Request"):
        if not started and state.running:
            msg = f"Ya hay un refresco en curso ({state.completed}/{state.total})."
            state = replace(state, message=msg)
        return request.app.state.templates.TemplateResponse(
            request, "partials/refresh_status.html", {"refresh_state": state}
        )
    msg = (
        "Refresco iniciado en segundo plano."
        if started
        else "Ya hay un refresco en curso."
    )
    return RedirectResponse(url=f"/?msg={quote_plus(msg)}", status_code=303)


@router.get("/actions/refresh/status", response_class=HTMLResponse)
def action_refresh_status(request: Request) -> HTMLResponse:
    return request.app.state.templates.TemplateResponse(
        request,
        "partials/refresh_status.html",
        {"refresh_state": refresh_manager.get_state()},
    )


@router.post("/actions/score")
def action_score(
    provider_name: str = Form(""),
    db: Session = Depends(get_db),
) -> RedirectResponse:
    try:
        _require_profile_text()
        provider = get_provider(provider_name)
        if provider.name not in dict(configured_providers()):  # cada intento fallido acerca a las ofertas a «score_failed»
            raise ProviderError("Conecta una IA en Conexiones antes de puntuar: la elegida no está configurada.")
    except ProviderError as exc:
        return RedirectResponse(url=f"/?msg={quote_plus(str(exc))}", status_code=303)
    if not pipeline_lock.acquire(blocking=False):
        return RedirectResponse(url=f"/?msg={quote_plus('Hay un refresco en curso; espera a que termine.')}", status_code=303)
    try:
        # Reintento manual: las ofertas rendidas tras 3 fallos (p. ej. cuota) vuelven a la cola
        db.execute(
            update(Job).where(Job.scoring_status == "score_failed").values(scoring_status="pending_score", score_attempts=0)
        )
        db.commit()
        prefs = load_preferences()
        run_prefilter_if_needed(db, prefs)
        recalculate_stored_scores_if_needed(db, prefs)
        summary = build_profile_summary()
        scored = score_pending_jobs(db, provider=provider, summary=summary, prefs=prefs)
    finally:
        pipeline_lock.release()

    today = datetime.now(UTC).strftime("%Y-%m-%d")
    usage = db.scalar(
        select(LlmUsage).where(LlmUsage.provider == provider.name, LlmUsage.usage_date == today).limit(1)
    )
    remaining_pending = (
        db.scalar(select(func.count(Job.id)).where(Job.scoring_status == "pending_score")) or 0
    )
    msg = f"Puntuación con {provider_label(provider.name)}: {scored} {'oferta evaluada' if scored == 1 else 'ofertas evaluadas'}."
    if remaining_pending > 0:
        msg += f" Quedan {remaining_pending} ofertas pendientes para el siguiente lote."
    if usage and usage.last_error:
        msg += f" Aviso: {usage.last_error}"
        if usage.quota_reset_info:
            msg += f" (Reset: {usage.quota_reset_info})"

    return RedirectResponse(url=f"/?msg={quote_plus(msg)}", status_code=303)


@router.get("/jobs/{job_id}", response_class=HTMLResponse)
def job_detail(
    request: Request,
    job_id: int,
    msg: str = "",
    err: str = "",
    provider: str = "",
    db: Session = Depends(get_db),
) -> HTMLResponse:
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Oferta no encontrada")
    docs = list(
        db.scalars(
            select(GeneratedDoc).where(GeneratedDoc.job_id == job_id).order_by(desc(GeneratedDoc.id))
        ).all()
    )
    doc_warnings: dict[int, list[str]] = {}
    if any(d.doc_type in {"cover_letter", "adapted_cv"} for d in docs):
        try:
            pdir = get_settings().profile_dir
            raw_profile = load_raw_profile(pdir)
            if any(raw_profile.values()):
                profile_corpus = "\n".join(raw_profile.values())
                job_corpus = f"{job.title}\n{job.description or ''}"
                for doc in docs:
                    if doc.doc_type in {"cover_letter", "adapted_cv"} and (
                        terms := find_ungrounded_terms(doc.content_md, profile_corpus, job_corpus, job.skills_missing)
                    ):
                        doc_warnings[doc.id] = terms
        except (ValueError, OSError):
            doc_warnings = {}
    return request.app.state.templates.TemplateResponse(
        request,
        "job_detail.html",
        {
            "job": job,
            "docs": docs,
            "doc_warnings": doc_warnings,
            "kanban_states": KANBAN_STATES,
            "default_provider": provider or default_provider_name(),
            "banner_message": msg or None,
            "gen_error": err or None,
            **_baremo_context([job]),
        },
    )


# Fuentes que solo dan un extracto: se puede pegar el texto completo
_SHORT_TEXT_SOURCES = ("adzuna", "jooble", "linkedin_email")
_MAX_PASTED_CHARS = 20_000


@router.post("/jobs/{job_id}/description")
def save_job_description(job_id: int, description: str = Form(""), db: Session = Depends(get_db)) -> RedirectResponse:
    text_value = description.replace("\r\n", "\n").strip()
    # Sin el candado, una búsqueda o puntuación en marcha taparía el texto nuevo o su descarte
    if not pipeline_lock.acquire(blocking=False):
        busy = "Hay una búsqueda o puntuación en curso; espera a que termine y vuelve a pegar el texto."
        return RedirectResponse(url=f"/jobs/{job_id}?err={quote_plus(busy)}", status_code=303)
    try:
        job = db.get(Job, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Oferta no encontrada")
        if job.source not in _SHORT_TEXT_SOURCES or job.scoring_status == "filtered_out":
            raise HTTPException(status_code=400, detail="En esta oferta no se puede cambiar el texto")
        if not text_value or len(text_value) > _MAX_PASTED_CHARS:
            error = "Pega el texto de la oferta, de 20.000 caracteres como mucho. No se ha cambiado nada."
            return RedirectResponse(url=f"/jobs/{job_id}?err={quote_plus(error)}", status_code=303)
        prefs = load_preferences()
        followed = has_follow_up(job, bool(job.generated_docs))
        job.description = text_value
        job.score_hash = STALE_SCORE  # la nota es del texto anterior hasta que se vuelva a puntuar
        job.score_attempts = 0
        ok, reason = evaluate_prefilter(job, prefs)
        if not ok and followed:
            db.rollback()  # la candidatura se queda como estaba y se puede pegar otro texto
            error = f"Con ese texto, la oferta no cumple tus condiciones: {reason}. Como ya la sigues, no se ha cambiado nada."
            return RedirectResponse(url=f"/jobs/{job_id}?err={quote_plus(error)}", status_code=303)
        job.prefilter_reason = reason
        if not ok:
            job.scoring_status = "filtered_out"
            msg = f"Texto guardado. Con él, la oferta no cumple tus condiciones y no se puntuará: {reason}"
        else:
            if job.scoring_status != "pending_prefilter":
                job.scoring_status = "pending_score"
            msg = "Texto guardado. Pulsa «Puntuar pendientes» en Ofertas para actualizar la nota."
        db.commit()
    finally:
        pipeline_lock.release()
    return RedirectResponse(url=f"/jobs/{job_id}?msg={quote_plus(msg)}", status_code=303)


@router.post("/jobs/{job_id}/kanban")
def quick_update_job_kanban(
    request: Request,
    job_id: int,
    kanban_status: str = Form(...),
    db: Session = Depends(get_db),
) -> Response:
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Oferta no encontrada")
    if kanban_status not in KANBAN_STATES:
        raise HTTPException(status_code=400, detail="Estado kanban no válido")
    job.kanban_status = kanban_status
    db.commit()
    if request.headers.get("HX-Request"):
        return Response(status_code=200)
    return RedirectResponse(url="/", status_code=303)


@router.post("/jobs/{job_id}/status")
def update_job_status(
    job_id: int,
    kanban_status: str = Form(...),
    notes: str = Form(""),
    db: Session = Depends(get_db),
) -> RedirectResponse:
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Oferta no encontrada")
    if kanban_status in KANBAN_STATES:
        job.kanban_status = kanban_status
    job.notes = notes
    db.commit()
    return RedirectResponse(url=f"/jobs/{job_id}", status_code=303)


@router.post("/jobs/{job_id}/generate")
def generate_job_doc(
    job_id: int,
    doc_type: str = Form(...),
    provider_name: str = Form(""),
    db: Session = Depends(get_db),
) -> RedirectResponse:
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Oferta no encontrada")

    if doc_type not in VALID_DOC_TYPES:
        raise HTTPException(status_code=400, detail=f"Tipo de documento no válido: {doc_type}")

    try:
        _require_profile_text()
        provider = get_provider(provider_name)
        summary = build_profile_summary()
        generate_document(db, job=job, doc_type=doc_type, provider=provider, summary=summary)
        return RedirectResponse(
            url=f"/jobs/{job_id}?provider={quote_plus(provider.name)}&msg={quote_plus('Documento preparado. Revísalo antes de enviarlo.')}",
            status_code=303,
        )
    except ProviderError as exc:
        return RedirectResponse(
            url=f"/jobs/{job_id}?provider={quote_plus(provider_name)}&err={quote_plus(str(exc))}",
            status_code=303,
        )


@router.post("/jobs/{job_id}/quick-pack")
def generate_quick_apply_pack(
    job_id: int,
    provider_name: str = Form(""),
    db: Session = Depends(get_db),
) -> RedirectResponse:
    """Modo 'Aplica en 5 min': genera carta + CV adaptado en 1 clic sin duplicar los ya existentes."""
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Oferta no encontrada")

    existing_types = {
        d.doc_type
        for d in db.scalars(select(GeneratedDoc).where(GeneratedDoc.job_id == job_id)).all()
    }
    missing = [dt for dt in ("cover_letter", "adapted_cv") if dt not in existing_types]
    if not missing:
        return RedirectResponse(
            url=f"/jobs/{job_id}?provider={quote_plus(provider_name)}&msg={quote_plus('La carta y el CV ya estaban preparados.')}",
            status_code=303,
        )

    try:
        _require_profile_text()
        provider = get_provider(provider_name)
        summary = build_profile_summary()
        for dt in missing:
            generate_document(db, job=job, doc_type=dt, provider=provider, summary=summary)
        return RedirectResponse(
            url=f"/jobs/{job_id}?provider={quote_plus(provider.name)}&msg={quote_plus('Carta y CV preparados. Revísalos antes de enviarlos.')}",
            status_code=303,
        )
    except ProviderError as exc:
        return RedirectResponse(
            url=f"/jobs/{job_id}?provider={quote_plus(provider_name)}&err={quote_plus(str(exc))}",
            status_code=303,
        )


@router.get("/jobs/{job_id}/docs/{doc_id}/download")
def download_job_doc(
    job_id: int,
    doc_id: int,
    db: Session = Depends(get_db),
) -> Response:
    doc = db.get(GeneratedDoc, doc_id)
    if doc is None or doc.job_id != job_id:
        raise HTTPException(status_code=404, detail="Documento no encontrado")
    filename = f"job-{job_id}-{doc.doc_type}-{doc.id}.md"
    return Response(
        content=doc.content_md,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/manual", response_class=HTMLResponse)
def manual_form(request: Request) -> HTMLResponse:
    return request.app.state.templates.TemplateResponse(request, "manual.html", {"error": None})


@router.post("/manual", response_model=None)
def manual_submit(
    request: Request,
    title: str = Form(""),
    company: str = Form(""),
    location: str = Form("Remoto"),
    url: str = Form(""),
    description: str = Form(""),
    db: Session = Depends(get_db),
) -> HTMLResponse | RedirectResponse:
    try:
        raw = build_manual_job(
            title=title,
            company=company,
            location=location,
            url=url or None,
            description=description,
        )
        ingest_jobs(db, [raw])
        run_prefilter(db, load_preferences())
        return RedirectResponse(url="/", status_code=303)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        return request.app.state.templates.TemplateResponse(
            request,
            "manual.html",
            {
                "error": f"No se ha guardado la oferta: {exc}",
                "form": {"title": title, "company": company, "location": location, "url": url, "description": description},
            },
        )


def _build_gaps_context(
    db: Session,
    status_filter: str = "",
    msg: str = "",
    gen_error: str | None = None,
    selected_provider: str | None = None,
) -> dict:
    top_jobs, ranked = get_top_jobs_and_gaps(db)
    all_proposals = list(
        db.scalars(select(ProjectProposal).order_by(desc(ProjectProposal.id))).all()
    )
    status_clean = status_filter.strip()
    if status_clean in PROJECT_STATUSES:
        proposals = [p for p in all_proposals if p.status == status_clean]
    else:
        status_clean = ""
        proposals = all_proposals

    counts = {st: sum(1 for p in all_proposals if p.status == st) for st in PROJECT_STATUSES}
    counts["all"] = len(all_proposals)
    from jobradar.generation.projects import _normalized_skill_set

    job_gap_sets = [_normalized_skill_set(j.skills_missing) for j in top_jobs]
    impact_counts = {
        p.id: count_matching_jobs_for_gaps(
            top_jobs, p.target_gaps, precomputed_job_gaps=job_gap_sets
        )
        for p in all_proposals
    }

    return {
        "ranked_gaps": ranked,
        "analyzed_jobs": len(top_jobs),
        "proposals": proposals,
        "proposal_counts": counts,
        "proposal_impact_counts": impact_counts,
        "project_statuses": PROJECT_STATUSES,
        "status_filter": status_clean,
        "default_provider": selected_provider or default_provider_name(),
        "banner_message": msg or None,
        "gen_error": gen_error,
    }


@router.get("/gaps", response_class=HTMLResponse)
def gaps_view(
    request: Request,
    status: str = "",
    msg: str = "",
    db: Session = Depends(get_db),
) -> HTMLResponse:
    ctx = _build_gaps_context(db, status_filter=status, msg=msg)
    return request.app.state.templates.TemplateResponse(request, "gaps.html", ctx)


@router.post("/gaps/projects/generate", response_model=None)
def generate_gap_projects(
    request: Request,
    provider_name: str = Form(""),
    count: int = Form(3),
    focus_skills: list[str] = Form(default=[]),
    custom_goal: str = Form(""),
    db: Session = Depends(get_db),
) -> HTMLResponse | RedirectResponse:
    try:
        _require_profile_text()
        provider = get_provider(provider_name)
        summary = build_profile_summary()
        created = generate_project_proposals(
            db,
            provider=provider,
            summary=summary,
            count=count,
            focus_skills=focus_skills,
            custom_goal=custom_goal,
        )
        msg = f"Proyectos nuevos: {len(created)}, propuestos con {provider_label(provider.name)}."
        return RedirectResponse(url=f"/gaps?msg={quote_plus(msg)}", status_code=303)
    except (ProviderError, ValueError) as exc:
        ctx = _build_gaps_context(
            db,
            gen_error=str(exc),
            selected_provider=provider_name,
        )
        return request.app.state.templates.TemplateResponse(request, "gaps.html", ctx)


@router.post("/gaps/projects/{proposal_id}/status")
def update_project_proposal_status(
    proposal_id: int,
    status: str = Form(...),
    db: Session = Depends(get_db),
) -> RedirectResponse:
    proposal = db.get(ProjectProposal, proposal_id)
    if proposal is None:
        raise HTTPException(status_code=404, detail="Propuesta de proyecto no encontrada")
    if status in PROJECT_STATUSES:
        if status == "completado":
            try:
                load_raw_profile(get_settings().profile_dir)  # antes de guardar nada: completarlo reconstruye el perfil
            except UnreadableCvError as exc:
                return RedirectResponse(url=f"/gaps?msg={quote_plus(str(exc))}", status_code=303)
        proposal.status = status
        db.commit()
        if status == "completado":
            with _profile_lock:
                queued = complete_project_proposal(db, proposal)
            msg = (
                f"«{proposal.title}» añadido a los proyectos de tu perfil. "
                f"Ofertas que se volverán a puntuar: {queued}."
            )
            return RedirectResponse(url=f"/gaps?msg={quote_plus(msg)}", status_code=303)
    return RedirectResponse(url="/gaps", status_code=303)


@router.post("/gaps/projects/{proposal_id}/delete")
def delete_project_proposal(
    proposal_id: int,
    db: Session = Depends(get_db),
) -> RedirectResponse:
    proposal = db.get(ProjectProposal, proposal_id)
    if proposal is None:
        raise HTTPException(status_code=404, detail="Propuesta de proyecto no encontrada")
    db.delete(proposal)
    db.commit()
    return RedirectResponse(url="/gaps", status_code=303)


_MAX_UPLOAD_BYTES = 5 * 1024 * 1024
_MAX_PDF_PAGES = 30

_profile_lock = threading.Lock()  # dos guardados a la vez mezclarían preferencias, CV y LinkedIn


def _read_profile_file(upload: UploadFile | None) -> tuple[str, bytes, str] | None:
    """Valida un CV o un LinkedIn subido y devuelve `(extensión, contenido, texto)`; `ValueError` si no sirve."""
    if upload is None or not upload.filename:
        return None
    ext = Path(upload.filename.strip()).suffix.lower()
    if ext not in {".pdf", ".md", ".txt"}:
        raise ValueError("Formato no permitido. Usa .pdf, .md o .txt.")
    content = upload.file.read(_MAX_UPLOAD_BYTES + 1)
    if len(content) > _MAX_UPLOAD_BYTES:
        raise ValueError("El archivo supera el máximo de 5 MB.")
    if ext == ".pdf":
        if not content.startswith(b"%PDF-"):
            raise ValueError("El archivo no es un PDF, aunque su nombre termine en .pdf.")
        try:
            pages = len(PdfReader(BytesIO(content)).pages)
            text = extract_pdf_text(BytesIO(content)) if pages <= _MAX_PDF_PAGES else ""
        except Exception:  # noqa: BLE001
            raise ValueError("El PDF está dañado o protegido con contraseña.") from None
        if pages > _MAX_PDF_PAGES:
            raise ValueError(f"El PDF supera el máximo de {_MAX_PDF_PAGES} páginas.")
    else:
        text = content.decode("utf-8", errors="replace")
    if not text.strip():
        raise ValueError("El archivo no tiene texto que se pueda leer; quizá sea un escaneo. Pega el texto en su casilla.")
    return ext, content, text.strip()


def _split_csv_lines(raw: str) -> list[str]:
    parts = re.split(r"[,;\n]+", raw or "")
    return [p.strip() for p in parts if p.strip()]


def _saved_texts(pdir: Path) -> dict[str, str]:
    """Textos guardados y su huella (con la de cv.pdf), que delata un formulario abierto antes del último cambio."""
    texts = {
        key: (pdir / name).read_text(encoding="utf-8", errors="replace") if (pdir / name).exists() else ""
        for key, name in (("cv_md_text", "cv.md"), ("linkedin_text", "linkedin.md"), ("projects_text", "projects.md"))
    }
    pdf = (pdir / "cv.pdf").read_bytes() if (pdir / "cv.pdf").exists() else b""
    parts = (json.dumps(list(texts.values())).encode(), pdf)  # por separado: del PDF no se ve el texto y hay que avisar
    return {**texts, "texts_digest": "-".join(hashlib.sha256(part).hexdigest() for part in parts)}


def _same_text(one: str, other: str) -> bool:
    """El navegador envía `\\r\\n` y al guardar se recortan los extremos."""
    return one.replace("\r\n", "\n").strip() == other.replace("\r\n", "\n").strip()


def _build_profile_view_context(
    *,
    prefs: Preferences | None = None,
    msg: str = "",
    error: str | None = None,
) -> dict:
    pdir = get_settings().profile_dir
    active_prefs = prefs or load_preferences(pdir)
    has_cv_pdf = (pdir / "cv.pdf").exists()

    summary_preview = None
    summary_path = pdir / "profile_summary.json"
    if summary_path.exists():
        try:
            from jobradar.profile.builder import ProfileSummary

            summary_preview = ProfileSummary.model_validate_json(summary_path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            summary_preview = None

    return {
        "prefs": active_prefs,
        "default_seniority": Preferences.model_fields["seniority"].default,
        **_saved_texts(pdir),
        "has_cv_pdf": has_cv_pdf,
        "summary_preview": summary_preview,
        "banner_message": msg or None,
        "error": error,
    }


@router.get("/profile", response_class=HTMLResponse)
def profile_view(request: Request, msg: str = "") -> HTMLResponse:
    ctx = _build_profile_view_context(msg=msg)
    return request.app.state.templates.TemplateResponse(request, "profile.html", ctx)


# Más estricto que `parse_salary`, que en una oferta se queda con la primera cifra que encuentre
# y rechaza lo ambiguo: «25,5» sin k o «25.000.50», donde el mismo signo separa miles y decimales
_SALARY_RE = re.compile(
    r"(?:\d{1,3}|\d{4,8}(?:[.,]\d{1,2})?|\d{1,3}(?:[.,]\d{1,2})?\s?k"
    r"|\d{1,3}([., \u00a0\u202f])\d{3}(?:\1\d{3})?(?:(?!\1)[.,]\d{1,2})?)\s?(?:€|eur|euros?)?",
    re.IGNORECASE,
)


def _read_salary(raw: str) -> int:
    """Sueldo escrito a mano, 0 si está en blanco; `ValueError` si no es un importe."""
    if not raw.strip():
        return 0
    if not _SALARY_RE.fullmatch(raw.strip()):
        raise ValueError("Esto no parece un sueldo. Escribe solo el importe bruto anual, por ejemplo 25.000.")
    return parse_salary(raw) or 0


@router.post("/profile", response_model=None)
def profile_save(
    request: Request,
    seniority: str = Form(""),
    target_roles: str = Form(""),
    country: str = Form(""),
    allowed_cities: str = Form(""),
    allow_remote_spain: str = Form(""),
    allow_remote_eu: str = Form(""),
    remote_min_preference: str = Form("hybrid"),
    current_gross_eur: str = Form(""),
    min_target_gross_eur: str = Form(""),
    three_year_goal_eur: str = Form(""),
    w_encaje_tecnico: int = Form(20),
    w_codigo_agentes: int = Form(25),
    w_salario_vs_actual: int = Form(25),
    w_remoto_flexibilidad: int = Form(15),
    w_crecimiento_producto: int = Form(15),
    want_more: str = Form(""),
    want_less: str = Form(""),
    favorite_companies: str = Form(""),
    dealbreakers: str = Form(""),
    candidate_name: str = Form(""),
    keep_city: str = Form(""),
    keep_current_role: str = Form(""),
    cv_text: str = Form(""),
    linkedin_text: str = Form(""),
    projects_text: str = Form(""),
    texts_digest: str = Form(""),
    cv_file: UploadFile | None = File(default=None),
    linkedin_file: UploadFile | None = File(default=None),
    db: Session = Depends(get_db),
) -> HTMLResponse | RedirectResponse:
    pdir = get_settings().profile_dir
    typed_salaries = {
        "current_gross_eur": current_gross_eur,
        "min_target_gross_eur": min_target_gross_eur,
        "three_year_goal_eur": three_year_goal_eur,
    }
    salaries: dict[str, int] = {}
    salary_errors: dict[str, str] = {}
    for name, raw in typed_salaries.items():
        try:
            salaries[name] = _read_salary(raw)
        except ValueError as exc:
            salary_errors[name] = str(exc)

    def reject(prefs: Preferences, error: str, field: str = "", *, stale: bool = False) -> HTMLResponse:
        error += " No se ha guardado nada"
        if any(upload and upload.filename for upload in (cv_file, linkedin_file)):
            error += ": vuelve a elegir tus archivos"  # el navegador no los conserva
        error += "."
        ctx = _build_profile_view_context(prefs=prefs, error=error)
        sent = {"cv_md_text": cv_text, "linkedin_text": linkedin_text, "projects_text": projects_text}
        if stale:  # huella nueva y lo guardado a la vista: así se puede revisar y volver a guardar
            sent = {key: value for key, value in sent.items() if value.strip()}
            ctx["saved_now"] = {key: ctx[key] for key, value in sent.items() if not _same_text(value, ctx[key])}
            ctx |= sent
        else:
            ctx |= {**sent, "texts_digest": texts_digest}
        ctx |= {"error_field": field, "typed_salaries": typed_salaries}
        return request.app.state.templates.TemplateResponse(request, "profile.html", ctx, status_code=400)

    with _profile_lock:
        current_prefs = load_preferences(pdir)
        first_save = not has_configured_profile(pdir)
        try:
            weights = WeightsConfig(
                encaje_tecnico=w_encaje_tecnico,
                codigo_agentes=w_codigo_agentes,
                salario_vs_actual=w_salario_vs_actual,
                remoto_flexibilidad=w_remoto_flexibilidad,
                crecimiento_producto=w_crecimiento_producto,
            )
            updated_prefs = Preferences(
                seniority=seniority.strip() or Preferences.model_fields["seniority"].default,
                target_roles=_split_csv_lines(target_roles),
                locations=LocationsConfig(
                    country=country.strip(),
                    allowed_cities=_split_csv_lines(allowed_cities),
                    allow_remote_spain=bool(allow_remote_spain),
                    allow_remote_eu=bool(allow_remote_eu),
                    remote_min_preference=(
                        remote_min_preference
                        if remote_min_preference in {"remote", "hybrid", "onsite"}
                        else "hybrid"
                    ),
                ),
                salary=SalaryConfig(**salaries),
                weights=weights,
                technologies=TechnologiesConfig(
                    want_more=_split_csv_lines(want_more),
                    want_less=_split_csv_lines(want_less),
                ),
                favorite_companies=_split_csv_lines(favorite_companies),
                blacklist_companies=current_prefs.blacklist_companies,
                dealbreakers=_split_csv_lines(dealbreakers),
                max_age_days=current_prefs.max_age_days,
                ats_max_age_days=current_prefs.ats_max_age_days,
                anonymize=AnonymizeConfig(
                    enabled=True,
                    candidate_name=candidate_name.strip(),
                    keep_city=keep_city.strip(),
                    keep_current_role=keep_current_role.strip(),
                ),
                rubric=current_prefs.rubric,
            )
        except ValueError as exc:
            return reject(current_prefs, str(exc))

        saved_digest = _saved_texts(pdir)["texts_digest"]
        if texts_digest and texts_digest != saved_digest:
            error = (
                "Tu perfil ha cambiado en otra pestaña. Si una casilla no coincide con lo guardado, debajo verás el texto "
                "guardado ahora: al guardar se sustituirá por el de la casilla. Las que estaban vacías traen lo guardado."
            )
            if (pdir / "cv.pdf").exists() and texts_digest.partition("-")[2] != saved_digest.partition("-")[2]:
                error += " Tu CV en PDF ha cambiado: si dejas texto en la casilla del CV, al guardar se borrará ese PDF."
            return reject(updated_prefs, error + " Revísalo y vuelve a guardar.", stale=True)

        field = "candidate_name"
        try:
            if not any(ch.isalnum() for ch in updated_prefs.anonymize.candidate_name):
                raise ValueError(
                    "Indica tu nombre completo en 'Nombre a ocultar': se elimina antes de enviar tu CV al modelo."
                )
            field = "target_roles"
            if not updated_prefs.target_roles:
                raise ValueError("Escribe al menos un puesto que buscas.")
            if salary_errors:
                field, error = next(iter(salary_errors.items()))
                raise ValueError(error)
            field = "cv_file"
            cv_upload = _read_profile_file(cv_file)
            if cv_upload is None and not cv_text.strip() and (pdir / "cv.pdf").exists():
                try:
                    extract_pdf_text(pdir / "cv.pdf")
                except Exception:  # noqa: BLE001
                    raise ValueError(
                        "El CV que tenías guardado está dañado y no se puede leer. Súbelo otra vez o pega su texto."
                    ) from None
            field = "linkedin_file"
            linkedin_upload = _read_profile_file(linkedin_file)
        except ValueError as exc:
            return reject(updated_prefs, str(exc), field)

        writes: dict[str, bytes] = {}
        deletes: list[str] = []
        if cv_upload is not None and cv_upload[0] == ".pdf":
            writes["cv.pdf"] = cv_upload[1]
            deletes.append("cv.md")  # el extractor prefiere cv.pdf: evita CVs duplicados
        elif cv := cv_upload[2] if cv_upload else cv_text.strip():
            writes["cv.md"] = f"{cv}\n".encode()
            deletes.append("cv.pdf")  # si no, cv.pdf antiguo taparía el texto nuevo
        elif texts_digest:
            deletes.append("cv.md")  # casilla vaciada; un cv.pdf no sale en ella y se conserva
        linkedin = linkedin_upload[2] if linkedin_upload else linkedin_text.strip()  # la casilla llega con el texto anterior
        for name, content in (("linkedin.md", linkedin), ("projects.md", projects_text.strip())):
            if content:
                writes[name] = f"{content}\n".encode()
            elif texts_digest:
                deletes.append(name)

        # Primero se escribe todo aparte y se borra al final: un disco lleno no deja a nadie sin CV
        pdir.mkdir(parents=True, exist_ok=True)
        try:
            for name, content in writes.items():
                (pdir / f"{name}.tmp").write_bytes(content)
            save_preferences(updated_prefs, pdir)
            for name in writes:
                (pdir / f"{name}.tmp").replace(pdir / name)
        finally:
            for name in writes:
                (pdir / f"{name}.tmp").unlink(missing_ok=True)
        for name in deletes:
            (pdir / name).unlink(missing_ok=True)

        build_profile_summary(pdir)

        msg = "Perfil guardado."
        if pipeline_lock.acquire(blocking=False):
            try:
                updated = recalculate_stored_scores_if_needed(db, updated_prefs)
            finally:
                pipeline_lock.release()
            if updated:
                msg += f" {updated} {'nota recalculada' if updated == 1 else 'notas recalculadas'}."
        else:
            msg += " Hay una búsqueda o puntuación en curso: las notas se recalcularán la próxima vez que puntúes."

    next_page = "/profile"
    if first_save and not is_default_configured():
        next_page = "/ai"
        msg += " Ahora conecta la IA que puntuará tus ofertas."
    return RedirectResponse(url=f"{next_page}?msg={quote_plus(msg)}", status_code=303)


_ai_test_lock = threading.Lock()


def _ai_view(
    request: Request, *, msg: str = "", error: str = "", opened: str = "", status: int = 200, **extra
) -> HTMLResponse:
    """Página Conexiones (/ai). Muestra solo lo guardado, nunca lo enviado, y de las claves solo si hay una."""
    settings = get_settings()
    providers = dict(configured_providers())
    current = default_provider_name()
    is_local = providers.get("compatible") == "Modelo local"
    if current == "compatible":
        current = "local" if is_local else "api"
    ready = is_default_configured()
    compatible = {"has_key": bool(settings.llm_api_key), "base_url": settings.llm_base_url, "model": settings.llm_model}
    empty = {"has_key": False, "base_url": "", "model": ""}
    fields = {
        "gemini": {"has_key": bool(settings.gemini_api_key), "model": settings.gemini_model},
        "groq": {"has_key": bool(settings.groq_api_key), "model": settings.groq_model},
        "agy": {"model": settings.agy_model},
        "api": empty if is_local else compatible,
        "local": compatible if is_local else empty,
    }
    for values in fields.values():
        # Una dirección con usuario o parámetros puede llevar una clave dentro
        if any(mark in values.get("base_url", "") for mark in "@?#"):
            values["base_url"] = ""
    ctx = {
        "fields": fields,
        "current": current if ready else "",
        "opened": opened or (current if ready else ""),
        "hidden_vars": hidden_by_system(),
        "has_adzuna": bool(settings.adzuna_app_id and settings.adzuna_app_key),
        "has_jooble": bool(settings.jooble_api_key),
        "has_infojobs": bool(settings.infojobs_client_id and settings.infojobs_client_secret),
        "has_rapidapi": bool(settings.rapidapi_key),
        "banner_message": msg or None,
        "error": error or None,
        **extra,
    }
    return request.app.state.templates.TemplateResponse(request, "ai.html", ctx, status_code=status)


@router.get("/ai", response_class=HTMLResponse)
def ai_view(request: Request, msg: str = "") -> HTMLResponse:
    return _ai_view(request, msg=msg)


@router.post("/ai", response_model=None)
def ai_save(
    request: Request,
    option: str = Form(""),
    api_key: str = Form(""),
    base_url: str = Form(""),
    model: str = Form(""),
) -> HTMLResponse | RedirectResponse:
    had_key = bool(get_settings().llm_api_key)
    try:
        save_ai_settings(values_from_form(option, api_key, base_url, model), ENV_FILE)
    except ProviderError as exc:
        retype = {
            "api": "la dirección y el modelo, y la clave si la habías puesto",
            "local": "la dirección y el modelo, y la clave si la habías puesto",
            "agy": "el modelo si lo habías cambiado",
        }.get(option, "la clave y el modelo si los habías cambiado")
        return _ai_view(request, error=f"{exc} Vuelve a escribir {retype}.", opened=option or "ninguna", status=400)
    msg = "IA guardada. Pulsa «Probar conexión» para comprobar que responde."
    if had_key and not get_settings().llm_api_key:
        msg += " La clave anterior se ha borrado porque era de otra dirección; si esta necesita clave, pégala y guarda."
    if pipeline_lock.locked():
        msg += " Hay una búsqueda o puntuación en curso: si está puntuando, terminará con la IA anterior."
    return RedirectResponse(url=f"/ai?msg={quote_plus(msg)}", status_code=303)


@router.post("/ai/test", response_class=HTMLResponse)
def ai_test(request: Request) -> HTMLResponse:
    """Prueba la IA guardada. Sin sesión de base de datos: un modelo local puede tardar 10 minutos."""
    error = ""
    if not _ai_test_lock.acquire(blocking=False):
        error = "Ya hay una prueba en marcha. Espera a que termine."
    else:
        try:
            get_provider().check_connection()
        except ProviderError as exc:
            error = str(exc)
        finally:
            _ai_test_lock.release()
    if request.headers.get("HX-Request"):
        return request.app.state.templates.TemplateResponse(
            request, "partials/ai_test.html", {"test_done": True, "test_error": error}
        )
    return _ai_view(request, test_done=True, test_error=error)


@router.post("/sources", response_model=None)
def sources_save(
    request: Request,
    app_id: str = Form(""),
    app_key: str = Form(""),
    jooble_key: str = Form(""),
    infojobs_id: str = Form(""),
    infojobs_secret: str = Form(""),
    rapidapi_key: str = Form(""),
) -> HTMLResponse | RedirectResponse:
    settings = get_settings()
    typed = {
        "ADZUNA_APP_ID": app_id,
        "ADZUNA_APP_KEY": app_key,
        "JOOBLE_API_KEY": jooble_key,
        "INFOJOBS_CLIENT_ID": infojobs_id,
        "INFOJOBS_CLIENT_SECRET": infojobs_secret,
        "RAPIDAPI_KEY": rapidapi_key,
    }
    # Casilla en blanco: se conserva lo guardado
    values = {name: value.strip() for name, value in typed.items() if value.strip()}
    pairs = (
        ("Adzuna", "el ID y la clave", ("ADZUNA_APP_ID", "ADZUNA_APP_KEY")),
        ("InfoJobs", "el Client ID y el Client secret", ("INFOJOBS_CLIENT_ID", "INFOJOBS_CLIENT_SECRET")),
    )
    try:
        if not values:
            raise ProviderError("No has escrito ninguna clave.")
        for label, both, names in pairs:
            if any(n in values for n in names) and not all(n in values or getattr(settings, n.lower()) for n in names):
                raise ProviderError(f"Hacen falta las dos cosas de {label}: {both}.")
        save_source_keys(values, ENV_FILE)
    except ProviderError as exc:
        return _ai_view(request, sources_error=f"{exc} Vuelve a escribirlo.", status=400)
    msg = "Claves guardadas. Busca ofertas para usarlas."
    return RedirectResponse(url=f"/ai?msg={quote_plus(msg)}", status_code=303)


@router.post("/sources/test", response_class=HTMLResponse)
def sources_test(request: Request) -> HTMLResponse:
    settings = get_settings()
    error = ""
    try:
        check_adzuna(settings.adzuna_app_id, settings.adzuna_app_key)
    except ProviderError as exc:
        error = str(exc)
    return _ai_view(request, sources_tested=True, sources_error=error)


def _parse_market_days(days_param: str) -> tuple[int | None, str]:
    clean = (days_param or "30").strip().lower()
    if clean == "all":
        return None, "all"
    if clean in {"30", "90"}:
        return int(clean), clean
    return 30, "30"


@router.get("/market", response_class=HTMLResponse)
def market_view(
    request: Request,
    days: str = "30",
    db: Session = Depends(get_db),
) -> HTMLResponse:
    days_val, days_key = _parse_market_days(days)
    report = build_market_report(db, days=days_val)
    return request.app.state.templates.TemplateResponse(
        request,
        "market.html",
        {"report": report, "days_key": days_key},
    )


@router.get("/market/export.md")
def market_export_md(
    days: str = "30",
    db: Session = Depends(get_db),
) -> Response:
    days_val, days_key = _parse_market_days(days)
    report = build_market_report(db, days=days_val)
    md = render_market_markdown(report)
    return Response(
        content=md,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="jobradar-market-{days_key}.md"'},
    )
