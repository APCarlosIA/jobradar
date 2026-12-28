"""Analítica local de mercado: bandas salariales, modalidad, demanda por stack y fuentes."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, UTC
import re
from statistics import median
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, load_only

from jobradar.fixtures_loader import source_label
from jobradar.generation.projects import normalize_skill_name
from jobradar.models import Job

_TRACKED_TECH_ALIASES: dict[str, str] = {
    "python": "Python",
    "typescript": "TypeScript",
    "fastapi": "FastAPI",
    "docker": "Docker",
    "kubernetes": "Kubernetes",
    "k8s": "Kubernetes",
    "rag": "RAG",
    "mcp": "MCP",
    "llm": "LLMs",
    "llms": "LLMs",
    "pytorch": "PyTorch",
    "langchain": "LangChain",
    "langgraph": "LangGraph",
    "vllm": "vLLM",
    "postgres": "PostgreSQL",
    "postgresql": "PostgreSQL",
    "aws": "AWS",
    "azure": "Azure",
    "gcp": "GCP",
    "google cloud": "GCP",
    "terraform": "Terraform",
    "redis": "Redis",
    "kafka": "Kafka",
    "react": "React",
    "golang": "Go",
    "rust": "Rust",
    "fine-tuning": "Fine-tuning",
    "fine tuning": "Fine-tuning",
    "finetuning": "Fine-tuning",
    "mlops": "MLOps",
    "ci/cd": "CI/CD",
}

_COMBINED_TECH_RE = re.compile(
    r"\b("
    r"python|typescript|fastapi|docker|kubernetes|k8s|rag|mcp|llms?|pytorch|"
    r"langchain|langgraph|vllm|postgresql|postgres|aws|azure|google cloud|gcp|"
    r"terraform|redis|kafka|react|golang|rust|fine[\s-]?tuning|mlops|ci/cd"
    r")\b",
    re.IGNORECASE,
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
    stmt = (
        select(Job)
        .options(
            load_only(
                Job.id,
                Job.source,
                Job.title,
                Job.description,
                Job.remote_type,
                Job.salary_min,
                Job.salary_max,
                Job.salary_currency,
                Job.salary_is_estimated,
                Job.score_total,
                Job.verdict,
                Job.skills_missing_json,
            )
        )
        .where(Job.scoring_status != "filtered_out")
    )
    if days is not None and days > 0:
        cutoff = (datetime.now(UTC) - timedelta(days=days)).replace(tzinfo=None)
        stmt = stmt.where(
            or_(
                (Job.posted_at.is_not(None)) & (Job.posted_at >= cutoff),
                (Job.posted_at.is_(None)) & (Job.fetched_at >= cutoff),
            )
        )

    total = 0
    published_sal: list[int] = []
    estimated_sal: list[int] = []
    mod_counter: Counter[str] = Counter()
    skill_counter: Counter[str] = Counter()
    source_stats: dict[str, dict[str, Any]] = {}

    for job in db.scalars(stmt).yield_per(500):
        total += 1
        mid = _extract_job_midpoint_eur(job)
        if mid is not None and mid > 0:
            if job.salary_is_estimated:
                estimated_sal.append(mid)
            else:
                published_sal.append(mid)

        mod = job.remote_type if job.remote_type in {"remote", "hybrid", "onsite"} else "unknown"
        mod_counter[mod] += 1

        # 1 sola pasada regex alternada + skills_missing normalizadas (máx. 1 vez por oferta)
        found_skills: set[str] = set()
        blob = f"{job.title or ''}\n{job.description or ''}"
        for m in _COMBINED_TECH_RE.finditer(blob):
            key = " ".join(m.group(1).lower().split())
            label = _TRACKED_TECH_ALIASES.get(key)
            if label:
                found_skills.add(label)
        for missing in job.skills_missing:
            norm = normalize_skill_name(missing)
            if norm:
                found_skills.add(norm)
        for sk in found_skills:
            skill_counter[sk] += 1

        src = source_label(job.source or "unknown")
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
        "has_adzuna": any(src["source"] == "adzuna" for src in sources_list),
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
    if report.get("has_adzuna", any(src["source"] == "adzuna" for src in report["sources"])):
        lines.extend(["", "Incluye datos de Adzuna: publicar cifras derivadas de ellos requiere una licencia de Adzuna."])
    return "\n".join(lines) + "\n"
