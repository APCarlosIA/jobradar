"""Rutas HTTP y HTMX de Job Radar."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, UTC
import math
import re
from urllib.parse import quote_plus, urlencode

import yaml
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import desc, func, literal_column, or_, select, text, update
from sqlalchemy.orm import Session, defer

from jobradar.analytics import build_market_report, render_market_markdown
from jobradar.config import get_settings
from jobradar.db import get_db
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
from jobradar.scoring.prefilter import run_prefilter, run_prefilter_if_needed
from jobradar.scoring.providers import get_provider
from jobradar.scoring.providers.base import ProviderError
from jobradar.scoring.scorer import (
    explain_weighted_score,
    recalculate_stored_scores_if_needed,
    score_pending_jobs,
)
from jobradar.sources.manual import build_manual_job
from jobradar.web.refresh_manager import pipeline_lock, refresh_manager

router = APIRouter()

_NO_PROFILE_MSG = (
    "Configura tu perfil en /profile (texto de CV, LinkedIn o proyectos y tu nombre a ocultar) "
    "antes de puntuar o generar documentos."
)


def _require_profile_text() -> None:
    """Evita enviar al LLM un perfil vacío o de relleno (veracidad de cartas/CV)."""
    if not has_profile_text():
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
    "encaje_tecnico": "Encaje técnico",
    "codigo_agentes": "Código y agentes",
    "salario_vs_actual": "Salario",
    "remoto_flexibilidad": "Remoto",
    "crecimiento_producto": "Producto",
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
    settings = get_settings()
    # Último resultado de cada fuente en la última búsqueda: ni fallos ya resueltos ni fuentes desactivadas
    latest_runs = select(func.max(SourceRun.id)).group_by(SourceRun.source_name)
    runs = db.scalars(select(SourceRun).where(SourceRun.id.in_(latest_runs)).order_by(desc(SourceRun.id))).all()
    recent_runs = [r for r in runs if runs[0].started_at - r.started_at < timedelta(hours=1)]
    today = datetime.now(UTC).strftime("%Y-%m-%d")
    usages = list(db.scalars(select(LlmUsage).where(LlmUsage.usage_date == today)).all())
    pending_count = (
        db.scalar(select(func.count(Job.id)).where(Job.scoring_status == "pending_score")) or 0
    )
    sources_list = sorted(s for s in db.scalars(select(Job.source).distinct()).all() if s)
    return {
        "recent_runs": recent_runs,
        "usages": usages,
        "pending_count": pending_count,
        "sources_list": sources_list,
        "kanban_states": KANBAN_STATES,
        "default_provider": settings.default_llm_provider,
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
    provider_name: str = Form("gemini"),
    db: Session = Depends(get_db),
) -> RedirectResponse:
    if not has_profile_text():
        return RedirectResponse(url=f"/?msg={quote_plus(_NO_PROFILE_MSG)}", status_code=303)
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
        provider = get_provider(provider_name)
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
    msg = f"Puntuación con '{provider.name}': {scored} ofertas evaluadas."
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
    settings = get_settings()
    return request.app.state.templates.TemplateResponse(
        request,
        "job_detail.html",
        {
            "job": job,
            "docs": docs,
            "kanban_states": KANBAN_STATES,
            "default_provider": provider or settings.default_llm_provider,
            "banner_message": msg or None,
            "gen_error": err or None,
            **_baremo_context([job]),
        },
    )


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
    provider_name: str = Form("gemini"),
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
    provider_name: str = Form("gemini"),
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
    location: str = Form("Valencia / Remoto"),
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

    settings = get_settings()
    return {
        "ranked_gaps": ranked,
        "analyzed_jobs": len(top_jobs),
        "proposals": proposals,
        "proposal_counts": counts,
        "proposal_impact_counts": impact_counts,
        "project_statuses": PROJECT_STATUSES,
        "status_filter": status_clean,
        "default_provider": selected_provider or settings.default_llm_provider,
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
    provider_name: str = Form("gemini"),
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
        msg = f"Proyectos nuevos: {len(created)}, propuestos con {provider.name}."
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
        proposal.status = status
        db.commit()
        if status == "completado":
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


_MAX_CV_UPLOAD_BYTES = 5 * 1024 * 1024
_ALLOWED_CV_EXTS = {".pdf", ".md", ".txt"}


def _split_csv_lines(raw: str) -> list[str]:
    parts = re.split(r"[,;\n]+", raw or "")
    return [p.strip() for p in parts if p.strip()]


def _build_profile_view_context(
    *,
    prefs: Preferences | None = None,
    msg: str = "",
    error: str | None = None,
) -> dict:
    pdir = get_settings().profile_dir
    active_prefs = prefs or load_preferences(pdir)
    cv_md_text = (pdir / "cv.md").read_text(encoding="utf-8", errors="replace") if (pdir / "cv.md").exists() else ""
    linkedin_text = (pdir / "linkedin.md").read_text(encoding="utf-8", errors="replace") if (pdir / "linkedin.md").exists() else ""
    projects_text = (pdir / "projects.md").read_text(encoding="utf-8", errors="replace") if (pdir / "projects.md").exists() else ""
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
        "cv_md_text": cv_md_text,
        "linkedin_text": linkedin_text,
        "projects_text": projects_text,
        "has_cv_pdf": has_cv_pdf,
        "summary_preview": summary_preview,
        "banner_message": msg or None,
        "error": error,
    }


@router.get("/profile", response_class=HTMLResponse)
def profile_view(request: Request, msg: str = "") -> HTMLResponse:
    ctx = _build_profile_view_context(msg=msg)
    return request.app.state.templates.TemplateResponse(request, "profile.html", ctx)


@router.post("/profile", response_model=None)
async def profile_save(
    request: Request,
    seniority: str = Form(""),
    target_roles: str = Form(""),
    country: str = Form("España"),
    allowed_cities: str = Form(""),
    allow_remote_spain: str = Form(""),
    allow_remote_eu: str = Form(""),
    remote_min_preference: str = Form("hybrid"),
    current_gross_eur: int = Form(20000),
    min_target_gross_eur: int = Form(30000),
    three_year_goal_eur: int = Form(55000),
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
    cv_file: UploadFile | None = File(default=None),
    db: Session = Depends(get_db),
) -> HTMLResponse | RedirectResponse:
    pdir = get_settings().profile_dir
    current_prefs = load_preferences(pdir)

    try:
        if not candidate_name.strip():
            raise ValueError(
                "Indica tu nombre completo en 'Nombre a ocultar': se elimina antes de enviar tu CV al modelo."
            )
        weights = WeightsConfig(
            encaje_tecnico=w_encaje_tecnico,
            codigo_agentes=w_codigo_agentes,
            salario_vs_actual=w_salario_vs_actual,
            remoto_flexibilidad=w_remoto_flexibilidad,
            crecimiento_producto=w_crecimiento_producto,
        )
        updated_prefs = Preferences(
            seniority=seniority.strip() or current_prefs.seniority,
            target_roles=_split_csv_lines(target_roles) or current_prefs.target_roles,
            locations=LocationsConfig(
                country=country.strip() or current_prefs.locations.country,
                allowed_cities=_split_csv_lines(allowed_cities) or current_prefs.locations.allowed_cities,
                allow_remote_spain=bool(allow_remote_spain),
                allow_remote_eu=bool(allow_remote_eu),
                remote_min_preference=(
                    remote_min_preference
                    if remote_min_preference in {"remote", "hybrid", "onsite"}
                    else "hybrid"
                ),
            ),
            salary=SalaryConfig(
                current_gross_eur=max(0, current_gross_eur),
                min_target_gross_eur=max(0, min_target_gross_eur),
                three_year_goal_eur=max(0, three_year_goal_eur),
            ),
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
                keep_city=keep_city.strip() or current_prefs.anonymize.keep_city,
                keep_current_role=keep_current_role.strip() or current_prefs.anonymize.keep_current_role,
            ),
            rubric=current_prefs.rubric,
        )
    except ValueError as exc:
        ctx = _build_profile_view_context(prefs=current_prefs, error=str(exc))
        return request.app.state.templates.TemplateResponse(request, "profile.html", ctx, status_code=400)

    # Validar subida opcional de CV (.pdf / .md / .txt, <= 5 MB, firma %PDF- si es PDF)
    cv_upload_bytes: bytes | None = None
    cv_upload_ext: str = ""
    if cv_file is not None and cv_file.filename:
        fname = cv_file.filename.strip()
        dot_idx = fname.rfind(".")
        cv_upload_ext = fname[dot_idx:].lower() if dot_idx != -1 else ""
        if cv_upload_ext not in _ALLOWED_CV_EXTS:
            ctx = _build_profile_view_context(
                prefs=updated_prefs,
                error="Formato de CV no permitido. Usa .pdf, .md o .txt.",
            )
            return request.app.state.templates.TemplateResponse(request, "profile.html", ctx, status_code=400)
        cv_upload_bytes = await cv_file.read(_MAX_CV_UPLOAD_BYTES + 1)
        if len(cv_upload_bytes) > _MAX_CV_UPLOAD_BYTES:
            ctx = _build_profile_view_context(
                prefs=updated_prefs,
                error="El archivo de CV supera el límite máximo de 5 MB.",
            )
            return request.app.state.templates.TemplateResponse(request, "profile.html", ctx, status_code=400)
        if cv_upload_ext == ".pdf":
            if not cv_upload_bytes.startswith(b"%PDF-"):
                ctx = _build_profile_view_context(
                    prefs=updated_prefs,
                    error="El archivo .pdf no tiene una cabecera PDF válida (%PDF-).",
                )
                return request.app.state.templates.TemplateResponse(request, "profile.html", ctx, status_code=400)
            import io
            from pypdf import PdfReader

            try:
                reader = PdfReader(io.BytesIO(cv_upload_bytes))
                if len(reader.pages) > 30:
                    raise ValueError("El PDF supera el máximo de 30 páginas.")
            except Exception as exc:  # noqa: BLE001
                ctx = _build_profile_view_context(
                    prefs=updated_prefs,
                    error=f"El archivo .pdf está dañado o no es legible ({exc}).",
                )
                return request.app.state.templates.TemplateResponse(request, "profile.html", ctx, status_code=400)

    pdir.mkdir(parents=True, exist_ok=True)
    save_preferences(updated_prefs, pdir)

    if cv_upload_bytes is not None:
        if cv_upload_ext == ".pdf":
            (pdir / "cv.md").unlink(missing_ok=True)  # el extractor prefiere cv.pdf: evita CVs duplicados
            (pdir / "cv.pdf").write_bytes(cv_upload_bytes)
        else:
            (pdir / "cv.pdf").unlink(missing_ok=True)
            (pdir / "cv.md").write_text(cv_upload_bytes.decode("utf-8", errors="replace"), encoding="utf-8")
    elif cv_text.strip():
        (pdir / "cv.pdf").unlink(missing_ok=True)  # si no, cv.pdf antiguo taparía el texto nuevo
        (pdir / "cv.md").write_text(cv_text.strip() + "\n", encoding="utf-8")

    if linkedin_text.strip():
        (pdir / "linkedin.md").write_text(linkedin_text.strip() + "\n", encoding="utf-8")
    if projects_text.strip():
        (pdir / "projects.md").write_text(projects_text.strip() + "\n", encoding="utf-8")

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
    return RedirectResponse(
        url=f"/profile?msg={quote_plus(msg)}",
        status_code=303,
    )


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
