"""Orquestación de puntuación por lotes, caché oferta+perfil y registro de uso."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, UTC
from time import monotonic

from sqlalchemy import select
from sqlalchemy.orm import Session, defer

from jobradar.config import get_settings
from jobradar.models import Job, JobScoreOutput, LlmUsage, SubScoresSchema
from jobradar.profile.builder import ProfileSummary
from jobradar.profile.preferences import Preferences, WeightsConfig
from jobradar.scoring.prompts import (
    PROMPT_VERSION,
    build_batch_scoring_messages,
    clip_job_description,
)
from jobradar.scoring.providers.base import (
    CutReplyError,
    InvalidReplyError,
    LLMProvider,
    ProviderError,
    QuotaExhaustedError,
    call_score_batch,
)


MAX_SCORE_ATTEMPTS = 3
MAX_SCORING_SECONDS = 120


def _register_failed_attempt(job: Job) -> None:
    """Cuenta un intento fallido; tras `MAX_SCORE_ATTEMPTS` la oferta sale de la cola para no bloquearla."""
    job.score_attempts = (job.score_attempts or 0) + 1
    if job.score_attempts >= MAX_SCORE_ATTEMPTS:
        job.scoring_status = "score_failed"


def compute_weighted_score(
    sub: SubScoresSchema,
    weights: WeightsConfig,
    verdict: str | None = None,
    company: str = "",
    favorite_companies: list[str] | None = None,
) -> float:
    """Calcula el score total (0-100) con pesos, bonus de empresa favorita y topes por elegibilidad/veto."""
    total = (
        sub.encaje_tecnico * weights.encaje_tecnico
        + sub.codigo_agentes * weights.codigo_agentes
        + sub.salario_vs_actual * weights.salario_vs_actual
        + sub.remoto_flexibilidad * weights.remoto_flexibilidad
        + sub.crecimiento_producto * weights.crecimiento_producto
    ) / 100.0

    is_viable = (
        verdict != "descartar"
        and sub.remoto_flexibilidad > 40
        and sub.encaje_tecnico > 35
        and sub.codigo_agentes > 25
    )
    if is_viable and company and favorite_companies:
        comp_lower = company.lower()
        if any(fav.lower() in comp_lower for fav in favorite_companies if fav.strip()):
            total = min(100.0, total + 3.0)

    # Topes duros para evitar que ofertas inviables (EE. UU., Staff/Manager o low-code puro) salgan arriba
    if sub.remoto_flexibilidad <= 20:
        total = min(total * 0.55, 42.0)
    elif sub.remoto_flexibilidad <= 40:
        total = min(total, 58.0)

    if sub.encaje_tecnico <= 35:
        total = min(total * 0.65, 45.0)

    if sub.codigo_agentes <= 25:
        total = min(total, 45.0)

    if verdict == "descartar":
        total = min(total, 48.0)

    return round(total, 1)


def explain_weighted_score(
    sub: SubScoresSchema,
    weights: WeightsConfig,
    verdict: str | None = None,
    company: str = "",
    favorite_companies: list[str] | None = None,
) -> tuple[float, float, list[str]]:
    """Desglosa `compute_weighted_score`: suma sin topes, total final y qué topes bajaron la nota."""
    raw = sum(getattr(sub, key) * weight for key, weight in weights.model_dump().items()) / 100.0
    total = compute_weighted_score(sub, weights, verdict, company, favorite_companies)

    caps = [
        ("remoto_flexibilidad", sub.remoto_flexibilidad <= 20, 0.55, 42.0),
        ("remoto_flexibilidad", 20 < sub.remoto_flexibilidad <= 40, 1.0, 58.0),
        ("encaje_tecnico", sub.encaje_tecnico <= 35, 0.65, 45.0),
        ("codigo_agentes", sub.codigo_agentes <= 25, 1.0, 45.0),
        ("verdict", verdict == "descartar", 1.0, 48.0),
    ]
    running, causes = raw, []
    for key, applies, factor, ceiling in caps:
        capped = min(running * factor, ceiling)
        if applies and capped < running:
            running = capped
            causes.append(key)
    return round(raw, 1), total, causes


def recalculate_stored_scores(db: Session, prefs: Preferences) -> int:
    """Recalcula `score_total` en ofertas ya puntuadas sin gastar cuota LLM."""
    scored_jobs = db.scalars(
        select(Job)
        .options(defer(Job.description), defer(Job.notes))
        .where(Job.subscores_json.is_not(None))
    ).all()
    updated = 0
    for job in scored_jobs:
        if job.source.startswith("fixture:"):
            continue
        try:
            sub = SubScoresSchema.model_validate(job.subscores)
        except ValueError:
            continue
        new_score = compute_weighted_score(
            sub,
            prefs.weights,
            verdict=job.verdict,
            company=job.company,
            favorite_companies=prefs.favorite_companies,
        )
        if job.score_total != new_score:
            job.score_total = new_score
            updated += 1
    db.commit()
    return updated


_LAST_WEIGHTS_HASH: dict[str, str] = {}


def compute_weights_hash(prefs: Preferences) -> str:
    """Hash determinista de los parámetros que afectan a `compute_weighted_score`."""
    payload = {
        "weights": prefs.weights.model_dump(),
        "favorite_companies": sorted(c.strip().lower() for c in prefs.favorite_companies if c.strip()),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def recalculate_stored_scores_if_needed(db: Session, prefs: Preferences) -> int:
    """Recalcula `score_total` solo si cambiaron pesos o empresas favoritas desde la última vez."""
    bind = db.get_bind()
    db_key = str(getattr(bind, "url", "default"))
    whash = compute_weights_hash(prefs)
    if _LAST_WEIGHTS_HASH.get(db_key) == whash:
        return 0
    updated = recalculate_stored_scores(db, prefs)
    _LAST_WEIGHTS_HASH[db_key] = whash
    return updated


def compute_score_hash(job: Job, summary: ProfileSummary) -> str:
    """Hash determinista oferta+perfil+versión de prompt (excluye salarios estimados por LLM)."""
    sal_min = None if job.salary_is_estimated else job.salary_min
    sal_max = None if job.salary_is_estimated else job.salary_max
    sal_cur = None if job.salary_is_estimated else job.salary_currency
    clipped_desc = clip_job_description(job.description or "")
    raw = (
        f"{PROMPT_VERSION}|{job.dedup_key}|{sal_min}|{sal_max}|"
        f"{sal_cur}|{clipped_desc}|{summary.profile_hash}"
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def get_or_create_usage(db: Session, provider_name: str) -> LlmUsage:
    """Fila de uso de hoy, ya confirmada: la llamada al modelo que sigue no debe retener la escritura en SQLite."""
    today = datetime.now(UTC).strftime("%Y-%m-%d")
    usage = db.scalar(
        select(LlmUsage)
        .where(LlmUsage.provider == provider_name, LlmUsage.usage_date == today)
        .limit(1)
    )
    if usage is None:
        usage = LlmUsage(provider=provider_name, usage_date=today, requests_count=0, jobs_scored_count=0)
        db.add(usage)
    db.commit()
    return usage


def score_pending_jobs(
    db: Session,
    provider: LLMProvider,
    summary: ProfileSummary,
    prefs: Preferences,
    batch_size: int | None = None,
    max_batches: int | None = None,
) -> int:
    """Puntúa ofertas `pending_score` en lotes del tamaño que admite el proveedor. Degrada con elegancia si falla cuota.

    No empieza lotes nuevos pasados `MAX_SCORING_SECONDS`. Salvo `max_batches` explícito, `agy` hace 1 lote y un
    modelo local solo tiene el límite de tiempo: sus lotes son pequeños y no gastan cuota. Por eso también sigue
    tras una respuesta inválida, pero no si falla la conexión.
    """
    batch_size = batch_size or provider.batch_size
    # Un modelo pequeño puede responder siempre mal a un lote: que no vuelva al frente y bloquee al resto
    order = (Job.score_attempts, Job.id) if provider.is_local or provider.retries_alone else (Job.id,)
    candidates = db.scalars(
        select(Job).where(Job.scoring_status == "pending_score").order_by(*order)
    ).all()

    to_score: list[Job] = []
    for job in candidates:
        shash = compute_score_hash(job, summary)
        if job.score_hash == shash and job.score_total is not None:
            job.scoring_status = "scored"
            job.score_attempts = 0
            continue
        to_score.append(job)

    if not to_score:
        db.commit()
        return 0

    usage = get_or_create_usage(db, provider.name)
    scored_count = 0
    if max_batches is None and provider.is_local:
        effective_max_batches = None
    elif max_batches is None:
        effective_max_batches = 1 if provider.name == "agy" else max(1, get_settings().max_score_batches)
    else:
        effective_max_batches = max_batches
    batches_run = 0
    started = monotonic()

    retried = [job for job in to_score if job.score_attempts] if provider.retries_alone else []
    fresh = [job for job in to_score if not (provider.retries_alone and job.score_attempts)]
    batches = [fresh[idx : idx + batch_size] for idx in range(0, len(fresh), batch_size)] + [[job] for job in retried]

    for batch in batches:
        if effective_max_batches is not None and batches_run >= effective_max_batches:
            break
        if batches_run and monotonic() - started >= MAX_SCORING_SECONDS:
            break
        batches_run += 1
        system_prompt, user_prompt = build_batch_scoring_messages(batch, summary, prefs)
        try:
            outputs: list[JobScoreOutput] = call_score_batch(
                provider, user_prompt, system_instruction=system_prompt
            )
            usage.requests_count += 1
            in_tok, out_tok = getattr(provider, "last_usage", (0, 0))
            usage.input_tokens = (usage.input_tokens or 0) + in_tok
            usage.output_tokens = (usage.output_tokens or 0) + out_tok
            usage.last_error = None
        except QuotaExhaustedError as exc:
            usage.requests_count += 1
            usage.last_error = str(exc)
            usage.quota_reset_info = exc.reset_info
            db.commit()
            break
        except CutReplyError as exc:
            usage.requests_count += 1
            in_tok, out_tok = getattr(provider, "last_usage", (0, 0))
            usage.input_tokens = (usage.input_tokens or 0) + in_tok
            usage.output_tokens = (usage.output_tokens or 0) + out_tok
            usage.last_error = str(exc)
            for job in batch:  # la próxima vez irán solas: así se descarta la que no cabe y no sus compañeras
                _register_failed_attempt(job)
            db.commit()
            break
        except ProviderError as exc:
            usage.last_error = str(exc)
            for job in batch:
                _register_failed_attempt(job)
            db.commit()
            if provider.is_local and isinstance(exc, InvalidReplyError):
                continue
            break

        by_id = {out.job_id: out for out in outputs}
        now = datetime.now(UTC)
        for job in batch:
            out = by_id.get(job.id)
            if out is None:
                _register_failed_attempt(job)
                continue
            job.score_total = compute_weighted_score(
                out.subpuntuaciones,
                prefs.weights,
                verdict=out.veredicto,
                company=job.company,
                favorite_companies=prefs.favorite_companies,
            )
            job.subscores_json = json.dumps(out.subpuntuaciones.model_dump())
            job.reasons_json = json.dumps(out.razones)
            job.risks_json = json.dumps(out.riesgos)
            job.skills_missing_json = json.dumps(out.skills_que_faltan)
            job.verdict = out.veredicto
            job.comparison_sentence = out.comparacion_actual
            job.role_summary = out.de_que_va
            job.scored_by_provider = provider.name
            job.scored_at = now
            if (job.salary_min is None or job.salary_is_estimated) and (
                out.salario_estimado_min is not None or out.salario_estimado_max is not None
            ):
                job.salary_min = out.salario_estimado_min if out.salario_estimado_min is not None else out.salario_estimado_max
                job.salary_max = out.salario_estimado_max if out.salario_estimado_max is not None else out.salario_estimado_min
                job.salary_currency = "EUR"
                job.salary_is_estimated = True

            job.score_hash = compute_score_hash(job, summary)
            job.scoring_status = "scored"
            job.score_attempts = 0

            scored_count += 1
            usage.jobs_scored_count += 1

        db.commit()

    return scored_count
