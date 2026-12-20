"""Tests TDD para generación de carta de presentación, CV adaptado y plan de cierre de gaps."""

from __future__ import annotations

import json
from pathlib import Path

from jobradar.db import get_engine, get_session_factory, init_db
from jobradar.generation.writer import VALID_DOC_TYPES, build_generation_prompt, generate_document
from jobradar.models import Job
from jobradar.profile.builder import ProfileSummary
from jobradar.scoring.providers.base import LLMProvider


class _StubWriterProvider(LLMProvider):
    name = "stub"

    def __init__(self, output: str = "# Documento generado\n\nContenido honesto.") -> None:
        self.output = output
        self.last_prompt = ""

    def score_batch(self, prompt: str):
        return []

    def generate_text(self, prompt: str) -> str:
        self.last_prompt = prompt
        return self.output


def _sample_job() -> Job:
    return Job(
        source="ashby:demo",
        dedup_key="demo|applied ai engineer|remote eu",
        title="Applied AI Engineer",
        company="DemoAI",
        location="Remote (EU)",
        remote_type="remote",
        description="Buscamos ingeniero Python para construir agentes con RAG, MCP y despliegue en Kubernetes.",
        reasons_json=json.dumps(["Experiencia real en Python y MCP", "Remoto en UE"]),
        risks_json=json.dumps(["Pide experiencia en producción con Kubernetes"]),
        skills_missing_json=json.dumps(["Kubernetes", "vLLM"]),
        comparison_sentence="Claramente mejor en código, salario y remoto que el puesto actual.",
    )


def test_writer_prompt_does_not_truncate_projects_or_linkedin() -> None:
    cv_long = "Experiencia en desarrollo backend y automatización. " * 70  # > 3500 chars
    linkedin_part = "LINKEDIN_MARKER: Especialización en sistemas agénticos y arquitectura cloud."
    projects_part = "PROJECTS_MARKER: Agente MCP en Python con evaluación automatizada."

    summary = ProfileSummary(
        profile_hash="abc1234567890123",
        skills=["Python", "MCP", "RAG"],
        github_links=["https://github.com/example-user/mcp-agent"],
        cv_text=cv_long,
        linkedin_text=linkedin_part,
        projects_text=projects_part,
        sanitized_context=f"{cv_long}\n\n{linkedin_part}\n\n{projects_part}",
    )

    prompt = build_generation_prompt(_sample_job(), summary, "cover_letter")
    assert "LINKEDIN_MARKER" in prompt
    assert "PROJECTS_MARKER" in prompt


def test_writer_prompt_includes_gaps_reasons_risks_and_comparison() -> None:
    summary = ProfileSummary(
        profile_hash="abc1234567890123",
        skills=["Python", "MCP"],
        sanitized_context="Perfil de ejemplo con Python y MCP.",
    )
    prompt = build_generation_prompt(_sample_job(), summary, "adapted_cv")
    assert "Kubernetes" in prompt
    assert "vLLM" in prompt
    assert "Experiencia real en Python y MCP" in prompt
    assert "Pide experiencia en producción con Kubernetes" in prompt
    assert "Claramente mejor en código" in prompt


def test_writer_supports_gap_plan_and_persists_generated_doc(tmp_path: Path) -> None:
    assert "gap_plan" in VALID_DOC_TYPES
    db_url = f"sqlite:///{tmp_path / 'writer.db'}"
    init_db(db_url)
    factory = get_session_factory(db_url)
    provider = _StubWriterProvider("# Plan de cierre de gaps\n- Practicar Kubernetes")
    summary = ProfileSummary(
        profile_hash="abc1234567890123",
        skills=["Python", "MCP"],
        projects_text="Proyecto MCP real en Python.",
        sanitized_context="Perfil de ejemplo.",
    )
    with factory() as db:
        job = _sample_job()
        db.add(job)
        db.commit()
        db.refresh(job)

        doc = generate_document(db, job=job, doc_type="gap_plan", provider=provider, summary=summary)
        assert doc.id is not None
        assert doc.doc_type == "gap_plan"
        assert doc.provider == "stub"
        assert "Kubernetes" in provider.last_prompt
        assert "Plan de cierre de gaps" in doc.content_md

    get_engine(db_url).dispose()
