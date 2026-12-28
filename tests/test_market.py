"""Tests TDD para el radar salarial y de demanda por stack (`analytics.py`)."""

from __future__ import annotations

from datetime import datetime, timedelta, UTC
import json

from jobradar.analytics import build_market_report, render_market_markdown
from jobradar.db import get_engine, get_session_factory, init_db
from jobradar.models import Job


def test_build_market_report_computes_salaries_modalities_skills_and_sources(tmp_path) -> None:
    db_url = f"sqlite:///{tmp_path / 'market.db'}"
    init_db(db_url)
    factory = get_session_factory(db_url)
    now = datetime.now(UTC)

    with factory() as db:
        db.add_all(
            [
                Job(
                    source="ashby:a",
                    dedup_key="m|1|r",
                    title="Applied AI Engineer",
                    company="A",
                    remote_type="remote",
                    description="Python, FastAPI, RAG, Docker y Kubernetes en producción.",
                    salary_min=50000,
                    salary_max=60000,
                    salary_currency="EUR",
                    salary_is_estimated=False,
                    scoring_status="scored",
                    score_total=88.0,
                    verdict="aplicar",
                    skills_missing_json=json.dumps(["Kubernetes", "vLLM"]),
                    fetched_at=now - timedelta(days=2),
                ),
                Job(
                    source="ashby:a",
                    dedup_key="m|2|r",
                    title="LLM Engineer",
                    company="B",
                    remote_type="hybrid",
                    description="Python, PyTorch, RAG y AWS.",
                    salary_min=40000,
                    salary_max=50000,
                    salary_currency="EUR",
                    salary_is_estimated=True,
                    scoring_status="scored",
                    score_total=76.0,
                    verdict="guardar",
                    skills_missing_json=json.dumps(["PyTorch"]),
                    fetched_at=now - timedelta(days=5),
                ),
                Job(
                    source="remotive",
                    dedup_key="m|3|r",
                    title="Backend Engineer",
                    company="C",
                    remote_type="remote",
                    description="Python, FastAPI, PostgreSQL y Docker.",
                    salary_min=45000,
                    salary_max=55000,
                    salary_currency="EUR",
                    salary_is_estimated=False,
                    scoring_status="scored",
                    score_total=82.0,
                    verdict="aplicar",
                    fetched_at=now - timedelta(days=10),
                ),
                # Oferta filtered_out -> debe excluirse del radar
                Job(
                    source="remotive",
                    dedup_key="m|4|r",
                    title="Sales Manager",
                    company="NoiseCo",
                    remote_type="onsite",
                    description="Salesforce CRM",
                    salary_min=150000,
                    salary_max=200000,
                    salary_currency="EUR",
                    salary_is_estimated=False,
                    scoring_status="filtered_out",
                    fetched_at=now - timedelta(days=1),
                ),
                # Oferta antigua (>30d) -> debe excluirse con days=30 pero entrar con days=None
                Job(
                    source="lever:old",
                    dedup_key="m|5|r",
                    title="Old AI Engineer",
                    company="OldCo",
                    remote_type="onsite",
                    description="Python y Terraform",
                    scoring_status="scored",
                    score_total=70.0,
                    verdict="guardar",
                    fetched_at=now - timedelta(days=60),
                ),
            ]
        )
        db.commit()

        rep_30 = build_market_report(db, days=30)
        assert rep_30["total_jobs"] == 3
        assert rep_30["salaries_published"]["count"] == 2
        assert rep_30["salaries_published"]["median"] == 52500
        assert rep_30["salaries_estimated"]["count"] == 1
        assert rep_30["salaries_estimated"]["median"] == 45000
        assert rep_30["modalities"]["remote"]["count"] == 2
        assert rep_30["modalities"]["hybrid"]["count"] == 1

        top_skills = {s["skill"]: s["count"] for s in rep_30["top_skills"]}
        assert top_skills["Python"] == 3
        assert top_skills["FastAPI"] == 2
        assert top_skills["Docker"] == 2

        by_src = {s["source"]: s for s in rep_30["sources"]}
        assert by_src["ashby:a"]["total"] == 2
        assert by_src["ashby:a"]["aplicar"] == 1

        rep_all = build_market_report(db, days=None)
        assert rep_all["total_jobs"] == 4

        md = render_market_markdown(rep_30)
        assert "# Radar de Mercado" in md
        assert "52.500" in md or "52500" in md
        assert "Python" in md

    get_engine(db_url).dispose()


def test_market_export_warns_about_adzuna_figures() -> None:
    report = {
        "days": 30, "total_jobs": 1, "top_skills": [],
        "salaries_published": {"count": 0, "median": 0, "p25": 0, "p75": 0},
        "salaries_estimated": {"count": 0, "median": 0, "p25": 0, "p75": 0},
        "modalities": {key: {"count": 0, "pct": 0} for key in ("remote", "hybrid", "onsite", "unknown")},
        "sources": [{"source": "adzuna", "total": 1, "aplicar": 0, "avg_score": None}],
    }
    assert "licencia de Adzuna" in render_market_markdown(report)
    report["sources"][0]["source"] = "remotive"
    assert "licencia de Adzuna" not in render_market_markdown(report)
