"""Tests unitarios y de integración web para propuestas de proyectos personales con IA."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from jobradar.db import get_engine, get_session_factory, init_db
from jobradar.generation.projects import (
    build_project_proposals_messages,
    generate_project_proposals,
    get_top_jobs_and_gaps,
    parse_project_proposals,
)
from jobradar.models import Job, LlmUsage, ProjectProposal
from jobradar.profile.builder import ProfileSummary
from jobradar.scoring.providers.base import LLMProvider, ProviderError, QuotaExhaustedError
from jobradar.web.app import create_app


class _FakeProjectProvider(LLMProvider):
    name = "fake_llm"

    def __init__(self, response_text: str | None = None, error: Exception | None = None) -> None:
        self.response_text = response_text or ""
        self.error = error
        self.last_prompt: str | None = None

    def score_batch(self, prompt: str):
        raise NotImplementedError

    def generate_text(self, prompt: str) -> str:
        self.last_prompt = prompt
        if self.error is not None:
            raise self.error
        return self.response_text


SAMPLE_LLM_JSON = json.dumps(
    [
        {
            "titulo": "Gateway de Inferencia Local con vLLM y Evaluación Automática",
            "resumen": "Servicio FastAPI que sirve modelos cuantizados con vLLM, mide latencia/throughput y evalúa calidad con pytest.",
            "dificultad": "intermedio",
            "horas_estimadas": 20,
            "gaps_cubiertos": ["vLLM", "Observabilidad LLM"],
            "stack_tecnologico": ["Python", "vLLM", "FastAPI", "Docker", "Prometheus"],
            "que_aprenderas": [
                "Despliegue y tuning de batching en vLLM",
                "Métricas de latencia TTFT y tokens/s",
                "Testing de regresión sobre salidas de LLMs",
            ],
            "hitos": [
                "Levantar vLLM en Docker con un modelo pequeño cuantizado",
                "Exponer un proxy FastAPI con streaming SSE",
                "Añadir métricas de latencia y dashboard básico",
                "Crear suite de evaluación automatizada y README con benchmarks",
            ],
            "como_venderlo_cv": "Diseñé un gateway de inferencia con vLLM y FastAPI reduciendo latencia p95 y añadiendo evaluación automatizada.",
        },
        {
            "titulo": "Mini Orquestador Multi-Agente con Kubernetes Jobs",
            "resumen": "Ejecuta tareas de agentes Python aisladas en contenedores desplegados sobre Kubernetes local (kind).",
            "dificultad": "básico",
            "horas_estimadas": 12,
            "gaps_cubiertos": ["Kubernetes"],
            "stack_tecnologico": ["Python", "Docker", "Kubernetes"],
            "que_aprenderas": ["Manifiestos de Jobs y ConfigMaps", "Aislamiento de ejecución de agentes"],
            "hitos": ["Crear imagen Docker del agente", "Definir Job YAML en kind", "Recolectar logs y resultados"],
            "como_venderlo_cv": "Orquesté ejecución aislada de agentes Python mediante Kubernetes Jobs.",
        },
    ],
    ensure_ascii=False,
)


def _sample_summary() -> ProfileSummary:
    return ProfileSummary(
        profile_hash="abc123",
        seniority="Junior",
        current_role_company="AI Engineer junior en Acme Consulting",
        location="Valencia, España",
        skills=["Python", "AI Agents", "FastAPI", "RAG"],
        interests=["vLLM", "Fine-tuning"],
        project_evidences=["Servidor MCP con Groq para consultas SQL"],
        github_links=["https://github.com/user/mcp-groq"],
        sanitized_context="Ingeniero informático con experiencia en Python, agentes IA y RAG.",
    )


def test_parse_project_proposals_handles_markdown_fence_and_accents() -> None:
    wrapped = f"Aquí tienes tus propuestas:\n```json\n{SAMPLE_LLM_JSON}\n```\n"
    parsed = parse_project_proposals(wrapped)
    assert len(parsed) == 2
    assert parsed[0].titulo.startswith("Gateway de Inferencia")
    assert parsed[1].dificultad == "basico"
    assert "vLLM" in parsed[0].gaps_cubiertos


def test_parse_project_proposals_rejects_invalid_or_empty() -> None:
    with pytest.raises(ProviderError):
        parse_project_proposals("esto no es json")

    with pytest.raises(ProviderError):
        parse_project_proposals("[]")


def test_build_prompt_includes_profile_gaps_focus_and_existing_titles(tmp_path) -> None:
    db_url = f"sqlite:///{tmp_path / 'prompt.db'}"
    init_db(db_url)
    factory = get_session_factory(db_url)

    with factory() as db:
        db.add(
            Job(
                source="remoteok",
                dedup_key="acme|ai|remote",
                title="AI Systems Engineer",
                company="AcmeAI",
                location="Remote EU",
                remote_type="remote",
                scoring_status="scored",
                score_total=88.0,
                verdict="aplicar",
                skills_missing_json=json.dumps(["vLLM", "Kubernetes"]),
            )
        )
        db.commit()
        top_jobs, ranked_gaps = get_top_jobs_and_gaps(db)

    prompt = "\n\n".join(
        build_project_proposals_messages(
            summary=_sample_summary(),
            ranked_gaps=ranked_gaps,
            top_jobs=top_jobs,
            count=3,
            focus_skills=["vLLM"],
            custom_goal="Proyecto de fin de semana sin coste de API",
            existing_titles=["Proyecto Antiguo Ya Hecho"],
        )
    )

    assert "Servidor MCP con Groq" in prompt
    assert "vLLM" in prompt
    assert "AcmeAI" in prompt
    assert "Proyecto de fin de semana sin coste de API" in prompt
    assert "Proyecto Antiguo Ya Hecho" in prompt
    get_engine(db_url).dispose()


def test_generate_project_proposals_persists_and_tracks_usage(tmp_path) -> None:
    db_url = f"sqlite:///{tmp_path / 'gen.db'}"
    init_db(db_url)
    factory = get_session_factory(db_url)
    provider = _FakeProjectProvider(response_text=SAMPLE_LLM_JSON)

    with factory() as db:
        db.add(
            Job(
                source="remoteok",
                dedup_key="co1|ml|remote",
                title="ML Inference Engineer",
                company="ScaleCo",
                location="Remote",
                remote_type="remote",
                scoring_status="scored",
                score_total=82.0,
                verdict="aplicar",
                skills_missing_json=json.dumps(["vLLM", "Kubernetes"]),
            )
        )
        db.commit()

        created = generate_project_proposals(
            db,
            provider=provider,
            summary=_sample_summary(),
            count=2,
        )
        assert len(created) == 2
        assert created[0].provider == "fake_llm"
        assert created[0].status == "propuesto"
        assert created[0].analyzed_jobs_count == 1
        assert "vLLM" in created[0].target_gaps
        assert len(created[0].milestones) == 4

        usage = db.scalar(select(LlmUsage).where(LlmUsage.provider == "fake_llm"))
        assert usage is not None
        assert usage.requests_count == 1
        assert usage.last_error is None

    get_engine(db_url).dispose()


def test_generate_project_proposals_requires_gaps_or_focus(tmp_path) -> None:
    db_url = f"sqlite:///{tmp_path / 'empty.db'}"
    init_db(db_url)
    factory = get_session_factory(db_url)
    provider = _FakeProjectProvider(response_text=SAMPLE_LLM_JSON)

    with factory() as db, pytest.raises(ValueError, match="gaps"):
        generate_project_proposals(db, provider=provider, summary=_sample_summary(), count=2)

    get_engine(db_url).dispose()


def test_generate_project_proposals_records_quota_error(tmp_path) -> None:
    db_url = f"sqlite:///{tmp_path / 'quota.db'}"
    init_db(db_url)
    factory = get_session_factory(db_url)
    provider = _FakeProjectProvider(
        error=QuotaExhaustedError("Cuota agotada", reset_info="mañana 00:00 UTC")
    )

    with factory() as db:
        db.add(
            Job(
                source="remoteok",
                dedup_key="co2|ml|remote",
                title="AI Engineer",
                company="QuotaCo",
                location="Remote",
                remote_type="remote",
                scoring_status="scored",
                score_total=79.0,
                verdict="aplicar",
                skills_missing_json=json.dumps(["vLLM"]),
            )
        )
        db.commit()

        with pytest.raises(QuotaExhaustedError):
            generate_project_proposals(db, provider=provider, summary=_sample_summary(), count=2)

        usage = db.scalar(select(LlmUsage).where(LlmUsage.provider == "fake_llm"))
        assert usage is not None
        assert usage.requests_count == 1
        assert usage.last_error == "Cuota agotada"
        assert usage.quota_reset_info == "mañana 00:00 UTC"

    get_engine(db_url).dispose()


def test_web_gaps_project_proposals_flow(tmp_path, monkeypatch) -> None:
    db_url = f"sqlite:///{tmp_path / 'web_projects.db'}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    import jobradar.db as db_mod
    import jobradar.web.routes as routes_mod

    db_mod._engine = None
    db_mod._SessionLocal = None

    fake_provider = _FakeProjectProvider(response_text=SAMPLE_LLM_JSON)
    monkeypatch.setattr(routes_mod, "get_provider", lambda _name=None: fake_provider)

    app = create_app()
    with TestClient(app) as client:
        # Generar propuestas desde /gaps
        r_gen = client.post(
            "/gaps/projects/generate",
            data={
                "provider_name": "gemini",
                "count": "2",
                "focus_skills": ["vLLM"],
                "custom_goal": "Enfocado a producción. Soy Test Person, test@example.com, 612 345 678",
            },
            follow_redirects=False,
        )
        assert r_gen.status_code == 303
        assert r_gen.headers["location"].startswith("/gaps?msg=")

        r_gaps = client.get(r_gen.headers["location"])
        assert r_gaps.status_code == 200
        assert "Gateway de Inferencia Local con vLLM" in r_gaps.text
        assert "Mini Orquestador Multi-Agente" in r_gaps.text

        # Verificar que el prompt recibió el focus_skill y el custom_goal
        assert fake_provider.last_prompt is not None
        assert "Enfocado a producción" in fake_provider.last_prompt
        for private in ("Test Person", "test@example.com", "612 345 678"):
            assert private not in fake_provider.last_prompt

        # Cambiar estado de la primera propuesta a en_curso
        factory = get_session_factory(db_url)
        with factory() as db:
            first_id = db.scalar(select(ProjectProposal.id).order_by(ProjectProposal.id))
            assert first_id is not None

        r_status = client.post(
            f"/gaps/projects/{first_id}/status",
            data={"status": "en_curso"},
            follow_redirects=True,
        )
        assert r_status.status_code == 200
        assert "en curso" in r_status.text

        # Filtrar por estado en_curso
        r_filtered = client.get("/gaps?status=en_curso")
        assert r_filtered.status_code == 200
        assert "Gateway de Inferencia Local con vLLM" in r_filtered.text
        assert "Mini Orquestador Multi-Agente" not in r_filtered.text

        # Eliminar propuesta
        r_del = client.post(f"/gaps/projects/{first_id}/delete", follow_redirects=True)
        assert r_del.status_code == 200
        assert "Gateway de Inferencia Local con vLLM" not in r_del.text

        # Error del proveedor se muestra en la UI sin romper
        failing_provider = _FakeProjectProvider(error=ProviderError("API temporalmente caída"))
        monkeypatch.setattr(routes_mod, "get_provider", lambda _name=None: failing_provider)
        r_err = client.post(
            "/gaps/projects/generate",
            data={"provider_name": "gemini", "count": "2"},
        )
        assert r_err.status_code == 200
        assert "API temporalmente caída" in r_err.text

    get_engine(db_url).dispose()
    db_mod._engine = None
    db_mod._SessionLocal = None


def test_get_top_jobs_and_gaps_normalizes_aliases_and_case(tmp_path) -> None:
    db_url = f"sqlite:///{tmp_path / 'gaps_norm.db'}"
    init_db(db_url)
    factory = get_session_factory(db_url)

    with factory() as db:
        db.add_all(
            [
                Job(
                    source="remotive",
                    dedup_key="a|ai|remote",
                    title="AI Engineer",
                    company="A",
                    scoring_status="scored",
                    score_total=82.0,
                    verdict="aplicar",
                    skills_missing_json=json.dumps(["docker", "k8s", "pytorch"]),
                ),
                Job(
                    source="remotive",
                    dedup_key="b|ai|remote",
                    title="LLM Engineer",
                    company="B",
                    scoring_status="scored",
                    score_total=78.0,
                    verdict="aplicar",
                    skills_missing_json=json.dumps(["Docker", "Kubernetes", "PyTorch"]),
                ),
            ]
        )
        db.commit()
        _, ranked = get_top_jobs_and_gaps(db)

    by_skill = {item["skill"]: item["count"] for item in ranked}
    assert by_skill.get("Docker") == 2
    assert by_skill.get("Kubernetes") == 2
    assert by_skill.get("PyTorch") == 2
    get_engine(db_url).dispose()


def test_complete_project_proposal_updates_profile_and_queues_affected_jobs(tmp_path, monkeypatch) -> None:
    from jobradar.generation.projects import complete_project_proposal, count_matching_jobs_for_gaps
    from jobradar.models import ProjectProposal

    db_url = f"sqlite:///{tmp_path / 'c2_loop.db'}"
    profile_dir = tmp_path / "profile_c2"
    profile_dir.mkdir()
    (profile_dir / "projects.md").write_text("# Proyectos\n- Proyecto previo\n", encoding="utf-8")
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("PROFILE_DIR", str(profile_dir))

    import jobradar.db as db_mod

    db_mod._engine = None
    db_mod._SessionLocal = None
    init_db(db_url)
    factory = get_session_factory(db_url)

    with factory() as db:
        j_affected = Job(
            source="remotive",
            dedup_key="c2|aff|remote",
            title="MLOps Engineer",
            company="K8sCo",
            scoring_status="scored",
            score_total=72.0,
            verdict="guardar",
            skills_missing_json=json.dumps(["k8s", "vLLM"]),
        )
        j_unrelated = Job(
            source="remotive",
            dedup_key="c2|unrel|remote",
            title="Frontend Engineer",
            company="WebCo",
            scoring_status="scored",
            score_total=70.0,
            verdict="guardar",
            skills_missing_json=json.dumps(["React"]),
        )
        proposal = ProjectProposal(
            title="Cluster de inferencia vLLM en Kubernetes",
            summary="Despliegue reproducible con Helm y benchmarks de latencia.",
            target_gaps_json=json.dumps(["Kubernetes", "vLLM"]),
            tech_stack_json=json.dumps(["Kubernetes", "vLLM", "Docker", "FastAPI"]),
            portfolio_pitch="Desplegué un servicio de inferencia vLLM escalable en Kubernetes.",
            status="en_curso",
        )
        db.add_all([j_affected, j_unrelated, proposal])
        db.commit()
        db.refresh(proposal)

        assert count_matching_jobs_for_gaps([j_affected, j_unrelated], proposal.target_gaps) == 1

        # Completar 1ª vez: inyecta en projects.md, reconstruye profile_summary.json y encola j_affected
        queued = complete_project_proposal(db, proposal, profile_dir=profile_dir)
        assert queued == 1

        # Completar 2ª vez: idempotente en projects.md (no duplica el bloque)
        complete_project_proposal(db, proposal, profile_dir=profile_dir)
        projects_md = (profile_dir / "projects.md").read_text(encoding="utf-8")
        assert projects_md.count(f"<!-- jobradar:project:{proposal.id} -->") == 1
        assert "Cluster de inferencia vLLM en Kubernetes" in projects_md
        assert (profile_dir / "profile_summary.json").exists()

        db.refresh(j_affected)
        db.refresh(j_unrelated)
        assert j_affected.scoring_status == "pending_score"
        assert j_unrelated.scoring_status == "scored"

    # Flujo web POST /gaps/projects/{id}/status -> completado muestra banner y badge en /gaps
    app = create_app()
    with TestClient(app) as client:
        r_gaps = client.get("/gaps")
        assert r_gaps.status_code == 200
        r_done = client.post(
            f"/gaps/projects/{proposal.id}/status",
            data={"status": "completado"},
            follow_redirects=False,
        )
        assert r_done.status_code == 303
        assert "msg=" in r_done.headers["location"]

    get_engine(db_url).dispose()
    db_mod._engine = None
    db_mod._SessionLocal = None


def test_proposals_prompt_fits_any_trade() -> None:
    system, _ = build_project_proposals_messages(summary=_sample_summary(), ranked_gaps=[], top_jobs=[])
    for text in ("curso", "certificación", "práctica", "No inventes", "titulación"):
        assert text in system
