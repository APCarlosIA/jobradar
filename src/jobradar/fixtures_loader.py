"""Carga idempotente de ofertas de ejemplo para arranque sin API keys."""

from __future__ import annotations

import json
from datetime import datetime, UTC
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from jobradar.config import get_settings
from jobradar.models import Job

FIXTURE_SOURCE_PREFIX = "fixture:"


_SOURCE_NAMES = {"ecyl": "Castilla y León (ECyL)", "feinaactiva": "Feina Activa"}


def source_label(source: str) -> str:
    """Nombre de la fuente en las páginas: las ofertas de ejemplo se agrupan como «ejemplo»."""
    return "ejemplo" if source.startswith(FIXTURE_SOURCE_PREFIX) else _SOURCE_NAMES.get(source, source)


def purge_sample_fixtures(db: Session, *, commit: bool = True) -> int:
    """Elimina las ofertas de ejemplo (`fixture:*`) de la base de datos."""
    result = db.execute(delete(Job).where(Job.source.like(f"{FIXTURE_SOURCE_PREFIX}%")))
    if commit:
        db.commit()
    return int(result.rowcount or 0)


def load_sample_fixtures_if_empty(db: Session, fixtures_path: Path | None = None) -> int:
    """Inserta las ofertas de ejemplo solo si la tabla `jobs` está vacía."""
    existing = db.scalar(select(Job.id).limit(1))
    if existing is not None:
        return 0

    path = fixtures_path or (get_settings().fixtures_dir / "sample_jobs.json")
    if not path.exists():
        return 0

    items = json.loads(path.read_text(encoding="utf-8"))
    inserted = 0
    for item in items:
        scored = item.get("scoring_status") == "scored"
        job = Job(
            source=item["source"],
            external_id=item.get("external_id"),
            canonical_url=item.get("canonical_url"),
            dedup_key=item["dedup_key"],
            title=item["title"],
            company=item["company"],
            location=item.get("location", "Desconocida"),
            remote_type=item.get("remote_type", "unknown"),
            description=item.get("description", ""),
            salary_min=item.get("salary_min"),
            salary_max=item.get("salary_max"),
            salary_currency=item.get("salary_currency", "EUR"),
            salary_is_estimated=bool(item.get("salary_is_estimated", False)),
            kanban_status=item.get("kanban_status", "nueva"),
            scoring_status=item.get("scoring_status", "pending_prefilter"),
            score_total=item.get("score_total"),
            subscores_json=json.dumps(item["subscores"]) if "subscores" in item else None,
            reasons_json=json.dumps(item["reasons"]) if "reasons" in item else None,
            risks_json=json.dumps(item["risks"]) if "risks" in item else None,
            skills_missing_json=json.dumps(item["skills_missing"]) if "skills_missing" in item else None,
            verdict=item.get("verdict"),
            comparison_sentence=item.get("comparison_sentence"),
            scored_by_provider=item.get("scored_by_provider"),
            scored_at=datetime.now(UTC) if scored else None,
        )
        db.add(job)
        inserted += 1

    db.commit()
    return inserted
