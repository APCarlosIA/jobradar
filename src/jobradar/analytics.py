"""Analítica local de mercado: bandas salariales, modalidad, demanda por stack y fuentes."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, UTC
import re
from statistics import median
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from jobradar.generation.projects import normalize_skill_name
from jobradar.models import Job

_TRACKED_TECH_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Python", re.compile(r"\bpython\b", re.IGNORECASE)),
    ("TypeScript", re.compile(r"\btypescript\b", re.IGNORECASE)),
    ("FastAPI", re.compile(r"\bfastapi\b", re.IGNORECASE)),
    ("Docker", re.compile(r"\bdocker\b", re.IGNORECASE)),
    ("Kubernetes", re.compile(r"\b(?:kubernetes|k8s)\b", re.IGNORECASE)),
    ("RAG", re.compile(r"\brag\b", re.IGNORECASE)),
    ("MCP", re.compile(r"\bmcp\b", re.IGNORECASE)),
    ("LLMs", re.compile(r"\bllms?\b", re.IGNORECASE)),
    ("PyTorch", re.compile(r"\bpytorch\b", re.IGNORECASE)),
    ("LangChain", re.compile(r"\blangchain\b", re.IGNORECASE)),
    ("LangGraph", re.compile(r"\blanggraph\b", re.IGNORECASE)),
    ("vLLM", re.compile(r"\bvllm\b", re.IGNORECASE)),
    ("PostgreSQL", re.compile(r"\b(?:postgres|postgresql)\b", re.IGNORECASE)),
    ("AWS", re.compile(r"\baws\b", re.IGNORECASE)),
    ("Azure", re.compile(r"\bazure\b", re.IGNORECASE)),
    ("GCP", re.compile(r"\b(?:gcp|google cloud)\b", re.IGNORECASE)),
    ("Terraform", re.compile(r"\bterraform\b", re.IGNORECASE)),
    ("Redis", re.compile(r"\bredis\b", re.IGNORECASE)),
    ("Kafka", re.compile(r"\bkafka\b", re.IGNORECASE)),
    ("React", re.compile(r"\breact\b", re.IGNORECASE)),
    ("Go", re.compile(r"\bgolang\b", re.IGNORECASE)),
    ("Rust", re.compile(r"\brust\b", re.IGNORECASE)),
    ("Fine-tuning", re.compile(r"\bfine[\s-]?tuning\b", re.IGNORECASE)),
    ("MLOps", re.compile(r"\bmlops\b", re.IGNORECASE)),
    ("CI/CD", re.compile(r"\bci/cd\b", re.IGNORECASE)),
)


def _salary_stats(values: list[int]) -> dict[str, int]:
    if not values:
        return {"count": 0, "p25": 0, "median": 0, "p75": 0}
    ordered = sorted(values)
    n = len(ordered)
    p25 = ordered[max(0, (n - 1) // 4)]
    p75 = ordered[min(n - 1, (3 * (n - 1)) // 4)]
    med = int(round(median(ordered)))
    return {"count": n, "p25": int(p25), "median": med, "p75": int(p75)}


def _extract_job_midpoint_eur(job: Job) -> int | None:
    if (job.salary_currency or "EUR").upper() != "EUR":
        return None
    if job.salary_min and job.salary_max:
        return int(round((job.salary_min + job.salary_max) / 2))
    if job.salary_min:
        return int(job.salary_min)
    if job.salary_max:
        return int(job.salary_max)
    return None


def build_market_report(db: Session, days: int | None = 30) -> dict[str, Any]:
    """Calcula métricas agregadas de mercado sobre ofertas relevantes (`scoring_status != 'filtered_out'`)."""
    stmt = select(Job).where(Job.scoring_status != "filtered_out")
    if days is not None and days > 0:
        cutoff = (datetime.now(UTC) - timedelta(days=days)).replace(tzinfo=None)
        stmt = stmt.where(
            or_(
                (Job.posted_at.is_not(None)) & (Job.posted_at >= cutoff),
                (Job.posted_at.is_(None)) & (Job.fetched_at >= cutoff),
            )
        )
    jobs = list(db.scalars(stmt).all())
    total = len(jobs)

    published_sal: list[int] = []
    estimated_sal: list[int] = []
    mod_counter: Counter[str] = Counter()
    skill_counter: Counter[str] = Counter()
    source_stats: dict[str, dict[str, Any]] = {}

    for job in jobs:
        mid = _extract_job_midpoint_eur(job)
        if mid is not None and mid > 0:
            if job.salary_is_estimated:
                estimated_sal.append(mid)
            else:
                published_sal.append(mid)

        mod = job.remote_type if job.remote_type in {"remote", "hybrid", "onsite"} else "unknown"
        mod_counter[mod] += 1

        # Skills detectadas en texto + skills_missing normalizadas (máx. 1 vez por oferta)
        found_skills: set[str] = set()
        blob = f"{job.title or ''}\n{job.description or ''}"
        for label, pattern in _TRACKED_TECH_PATTERNS:
            if pattern.search(blob):
                found_skills.add(label)
        for missing in job.skills_missing:
            norm = normalize_skill_name(missing)
            if norm:
                found_skills.add(norm)
        for sk in found_skills:
            skill_counter[sk] += 1

        src = job.source or "unknown"
        entry = source_stats.setdefault(
            src, {"source": src, "total": 0, "aplicar": 0, "scores": []}
        )
        entry["total"] += 1
        if job.verdict == "aplicar":
            entry["aplicar"] += 1
        if job.score_total is not None:
            entry["scores"].append(float(job.score_total))

    modalities = {
        key: {
            "count": mod_counter.get(key, 0),
            "pct": round((mod_counter.get(key, 0) / total) * 100, 1) if total else 0.0,
        }
        for key in ("remote", "hybrid", "onsite", "unknown")
    }

    top_skills = [
        {
            "skill": sk,
            "count": cnt,
            "pct": round((cnt / total) * 100, 1) if total else 0.0,
        }
        for sk, cnt in skill_counter.most_common(15)
    ]

    sources_list = []
    for entry in source_stats.values():
        scores = entry["scores"]
        avg_score = round(sum(scores) / len(scores), 1) if scores else None
        sources_list.append(
            {
                "source": entry["source"],
                "total": entry["total"],
                "aplicar": entry["aplicar"],
                "avg_score": avg_score,
            }
        )
    sources_list.sort(key=lambda x: (-x["aplicar"], -x["total"], x["source"]))

    return {
        "days": days,
        "total_jobs": total,
        "salaries_published": _salary_stats(published_sal),
        "salaries_estimated": _salary_stats(estimated_sal),
        "modalities": modalities,
        "top_skills": top_skills,
        "sources": sources_list[:15],
    }


def render_market_markdown(report: dict[str, Any]) -> str:
    """Exporta el informe de mercado en Markdown listo para compartir o guardar."""
    window = f"últimos {report['days']} días" if report["days"] else "todo el histórico"
    pub = report["salaries_published"]
    est = report["salaries_estimated"]
    mods = report["modalities"]

    lines = [
        f"# Radar de Mercado — Job Radar ({window})",
        "",
        f"- **Ofertas relevantes analizadas:** {report['total_jobs']}",
        f"- **Salarios publicados (EUR):** {pub['count']} ofertas · mediana {pub['median']} EUR (p25: {pub['p25']} / p75: {pub['p75']})",
        f"- **Salarios estimados (EUR):** {est['count']} ofertas · mediana {est['median']} EUR (p25: {est['p25']} / p75: {est['p75']})",
        "",
        "## Modalidad de trabajo",
        f"- Remoto: {mods['remote']['count']} ({mods['remote']['pct']}%)",
        f"- Híbrido: {mods['hybrid']['count']} ({mods['hybrid']['pct']}%)",
        f"- Presencial: {mods['onsite']['count']} ({mods['onsite']['pct']}%)",
        f"- Sin especificar: {mods['unknown']['count']} ({mods['unknown']['pct']}%)",
        "",
        "## Top tecnologías demandadas",
    ]
    for item in report["top_skills"]:
        lines.append(f"- **{item['skill']}**: {item['count']} ofertas ({item['pct']}%)")
    lines.extend(["", "## Rendimiento por fuente"])
    for src in report["sources"]:
        avg_txt = f"{src['avg_score']}" if src["avg_score"] is not None else "N/A"
        lines.append(
            f"- **{src['source']}**: {src['total']} ofertas · {src['aplicar']} aplicar · score medio {avg_txt}"
        )
    return "\n".join(lines) + "\n"
