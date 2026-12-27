"""Tests TDD del verificador anti-alucinaciones en borradores generados por IA."""

from __future__ import annotations

import json
import time

import jobradar.db as db_mod
import pytest
from fastapi.testclient import TestClient

from jobradar.config import get_settings
from jobradar.db import get_session_factory, init_db
from jobradar.generation.grounding import find_ungrounded_terms
from jobradar.models import GeneratedDoc, Job
from jobradar.web.app import create_app


def test_flags_offer_tech_claimed_in_cv_when_absent_from_profile() -> None:
    profile = "Desarrollador backend con Python, FastAPI, SQL y Docker en producción."
    offer = "Buscamos AI/Data Engineer con Python, Kubernetes, Kafka y Rust."
    draft = (
        "# CV Adaptado\n"
        "- Desarrollo de APIs en Python y FastAPI con Docker.\n"
        "- Despliegue en producción con Kubernetes y pipelines de eventos en Kafka."
    )
    assert find_ungrounded_terms(draft, profile, offer, skills_missing=["Kubernetes", "Kafka"]) == [
        "Kubernetes",
        "Kafka",
    ]


def test_token_boundaries_distinguish_c_cpp_java_javascript_dotnet_and_go() -> None:
    profile = "Experiencia con C++, JavaScript y Python. Ready to go, siempre buscando algo más."
    offer = "Requisitos: C, C++, Java, JavaScript, .NET, Go y R."

    clean_draft = "He trabajado con C++, JavaScript y Python; con ganas de ir (ready to go) a por algo más."
    assert find_ungrounded_terms(clean_draft, profile, offer, skills_missing=["C", "Java", ".NET", "Go", "R"]) == []

    hallucinated = "Experiencia sólida programando en C, Java, .NET, Go y análisis en R."
    assert find_ungrounded_terms(hallucinated, profile, offer, skills_missing=["C", "Java", ".NET", "Go", "R"]) == [
        "C",
        "Java",
        ".NET",
        "Go",
        "R",
    ]


def test_honest_gap_acknowledgement_is_not_flagged() -> None:
    profile = "Ingeniero de software con Python, FastAPI y Docker."
    offer = "Imprescindible Python, Docker y Kubernetes."

    honest = (
        "Aunque no tengo experiencia previa en Kubernetes, despliego servicios contenedorizados a diario con Docker "
        "y tengo una base transferible directa."
    )
    assert find_ungrounded_terms(honest, profile, offer, skills_missing=["Kubernetes"]) == []

    contradictory = honest + "\n\nSkills principales: Python, Docker, Kubernetes."
    assert find_ungrounded_terms(contradictory, profile, offer, skills_missing=["Kubernetes"]) == ["Kubernetes"]


def test_job_detail_shows_warning_on_cv_and_letter_but_never_on_gap_plan(tmp_path, monkeypatch) -> None:
    pdir = tmp_path / "profile"
    pdir.mkdir()
    (pdir / "cv.md").write_text("Backend Engineer con Python, FastAPI y Docker.", encoding="utf-8")
    (pdir / "preferences.yaml").write_text(
        "target_roles:\n  - Backend Engineer\nanonymize:\n  candidate_name: Ana Prueba\n",
        encoding="utf-8",
    )
    db_url = f"sqlite:///{tmp_path / 'grounding.db'}"
    monkeypatch.setenv("PROFILE_DIR", str(pdir))
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    db_mod._engine = None
    db_mod._SessionLocal = None

    init_db(db_url)
    factory = get_session_factory(db_url)
    with factory() as db:
        job = Job(
            source="manual",
            dedup_key="acme|backend|remote",
            title="Backend Engineer (Python & Terraform)",
            company="Acme Cloud",
            location="Remoto",
            description="Buscamos experiencia con Python, Docker y Terraform en AWS.",
            scoring_status="scored",
            score_total=82.0,
            skills_missing_json=json.dumps(["Terraform"]),
        )
        db.add(job)
        db.flush()
        for dtype in ("adapted_cv", "cover_letter", "gap_plan"):
            db.add(
                GeneratedDoc(
                    job_id=job.id,
                    doc_type=dtype,
                    content_md=f"Texto de {dtype}: infraestructura gestionada con Terraform y Python.",
                    provider="gemini",
                )
            )
        db.commit()
        jid = job.id

    with TestClient(create_app()) as client:
        resp = client.get(f"/jobs/{jid}")
        assert resp.status_code == 200
        html = resp.text
        assert html.count("Revisa antes de enviar:") == 2
        # El bloque de gap_plan no lleva aviso
        gap_section = html.split("Plan para lo que te falta, con Gemini")[1].split("</details>")[0]
        assert "Revisa antes de enviar:" not in gap_section


def test_job_detail_renders_cleanly_when_profile_missing_or_cv_corrupt(tmp_path, monkeypatch) -> None:
    pdir = tmp_path / "profile-corrupt"
    pdir.mkdir()
    (pdir / "cv.pdf").write_bytes(b"esto-no-es-un-pdf")
    db_url = f"sqlite:///{tmp_path / 'corrupt.db'}"
    monkeypatch.setenv("PROFILE_DIR", str(pdir))
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    db_mod._engine = None
    db_mod._SessionLocal = None

    init_db(db_url)
    factory = get_session_factory(db_url)
    with factory() as db:
        job = Job(
            source="manual",
            dedup_key="acme|corrupt|remote",
            title="Python Engineer",
            company="Acme",
            location="Remoto",
            description="Python y Kubernetes.",
            skills_missing_json=json.dumps(["Kubernetes"]),
        )
        db.add(job)
        db.flush()
        db.add(
            GeneratedDoc(
                job_id=job.id,
                doc_type="adapted_cv",
                content_md="Experiencia en Python y Kubernetes.",
                provider="gemini",
            )
        )
        db.commit()
        jid = job.id

    with TestClient(create_app()) as client:
        resp = client.get(f"/jobs/{jid}")
        assert resp.status_code == 200
        assert "Experiencia en Python y Kubernetes." in resp.text
        assert "Revisa antes de enviar:" not in resp.text


def test_aspirational_want_more_does_not_suppress_hallucination_warning(tmp_path, monkeypatch) -> None:
    pdir = tmp_path / "profile-want-more"
    pdir.mkdir()
    (pdir / "cv.md").write_text("Backend Engineer con Python y Docker.", encoding="utf-8")
    (pdir / "preferences.yaml").write_text(
        "target_roles:\n  - Backend Engineer\ntechnologies:\n  want_more:\n    - Kubernetes\n"
        "anonymize:\n  candidate_name: Ana Prueba\n",
        encoding="utf-8",
    )
    db_url = f"sqlite:///{tmp_path / 'want_more.db'}"
    monkeypatch.setenv("PROFILE_DIR", str(pdir))
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    db_mod._engine = None
    db_mod._SessionLocal = None

    init_db(db_url)
    factory = get_session_factory(db_url)
    with factory() as db:
        job = Job(
            source="manual",
            dedup_key="acme|wantmore|remote",
            title="Python & Kubernetes Engineer",
            company="Acme",
            location="Remoto",
            description="Buscamos experiencia con Python y Kubernetes.",
            skills_missing_json=json.dumps(["Kubernetes"]),
        )
        db.add(job)
        db.flush()
        db.add(
            GeneratedDoc(
                job_id=job.id,
                doc_type="adapted_cv",
                content_md="3 años operando clústeres de Kubernetes en producción.",
                provider="gemini",
            )
        )
        db.commit()
        jid = job.id

    with TestClient(create_app()) as client:
        resp = client.get(f"/jobs/{jid}")
        assert resp.status_code == 200
        assert "Revisa antes de enviar:" in resp.text
        assert "Kubernetes" in resp.text


def test_job_detail_survives_missing_profile_and_corrupt_preferences_yaml(tmp_path, monkeypatch) -> None:
    pdir = tmp_path / "profile-broken-yaml"
    db_url = f"sqlite:///{tmp_path / 'broken_yaml.db'}"
    monkeypatch.setenv("PROFILE_DIR", str(pdir))
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    db_mod._engine = None
    db_mod._SessionLocal = None

    init_db(db_url)
    factory = get_session_factory(db_url)
    with factory() as db:
        job = Job(
            source="manual",
            dedup_key="acme|yaml|remote",
            title="Python & Terraform Engineer",
            company="Acme",
            location="Remoto",
            description="Python y Terraform.",
            skills_missing_json=json.dumps(["Terraform"]),
        )
        db.add(job)
        db.flush()
        db.add(
            GeneratedDoc(
                job_id=job.id,
                doc_type="adapted_cv",
                content_md="Experiencia con Python y Terraform.",
                provider="gemini",
            )
        )
        db.commit()
        jid = job.id

    with TestClient(create_app()) as client:
        # 1. Carpeta de perfil inexistente
        r_missing = client.get(f"/jobs/{jid}")
        assert r_missing.status_code == 200
        assert "Revisa antes de enviar:" not in r_missing.text

        # 2. CV válido pero preferences.yaml con sintaxis YAML rota
        pdir.mkdir()
        (pdir / "cv.md").write_text("Experiencia en Python.", encoding="utf-8")
        (pdir / "preferences.yaml").write_text(":::yaml_roto:\n  - [sin_cerrar", encoding="utf-8")
        r_yaml = client.get(f"/jobs/{jid}")
        assert r_yaml.status_code == 200


def test_disclaimer_on_one_tech_does_not_excuse_another_in_same_sentence() -> None:
    profile = "Ingeniero backend con Python y FastAPI."
    offer = "Requisitos: Python, Docker, Kubernetes y Terraform."

    mixed_1 = "Aunque no tengo experiencia en Kubernetes, lideré migraciones con Terraform en producción."
    assert find_ungrounded_terms(mixed_1, profile, offer, skills_missing=["Kubernetes", "Terraform"]) == ["Terraform"]

    mixed_2 = "Aunque no tengo experiencia en Docker, sí he trabajado con Kubernetes."
    assert find_ungrounded_terms(mixed_2, profile, offer, skills_missing=["Docker", "Kubernetes"]) == ["Kubernetes"]


def test_hyphen_ampersand_and_lowercase_skills_missing_do_not_false_positive() -> None:
    profile = "Desarrollador con Python."
    offer = "Se valora C, R y Go."

    prose = "Colaboración con el equipo de R&D, interlocución C-level, mantenimiento Objective-C y ready to go."
    assert find_ungrounded_terms(prose, profile, offer, skills_missing=["go", "c", "r"]) == []

    claimed = "Experiencia directa programando en Go, C y R."
    assert find_ungrounded_terms(claimed, profile, offer, skills_missing=["go", "c", "r"]) == ["Go", "C", "R"]


def test_disclaimer_covers_the_whole_list_and_later_asides() -> None:
    offer = "Docker, Kubernetes, Terraform y Helm."
    skills = ["Docker", "Kubernetes", "Terraform", "Helm"]
    for honest in (
        "No tengo experiencia en Docker, Kubernetes, Terraform ni Helm.",
        "Me interesa Kubernetes, que estoy aprendiendo.",
        "Kubernetes y Helm, aprendiendo actualmente.",
    ):
        assert find_ungrounded_terms(honest, "Python.", offer, skills) == [], honest
    claimed = "No tengo experiencia en Docker pero he desplegado con Kubernetes, Terraform y Helm."
    assert find_ungrounded_terms(claimed, "Python.", offer, skills) == ["Kubernetes", "Terraform", "Helm"]


@pytest.mark.parametrize(
    ("doc", "expected"),
    [
        ("Despliego Kubernetes en producción y no tengo experiencia en Terraform.", ["Kubernetes"]),
        ("No tengo experiencia en Terraform y despliego Kubernetes a diario.", ["Kubernetes"]),
        ("Lideré migraciones con Terraform, aunque no tengo experiencia en gestión de equipos.", ["Terraform"]),
        ("Despliego con Kubernetes en producción, aprendiendo a optimizar costes.", ["Kubernetes"]),
        ("Despliego con Helm a diario y tengo una base transferible directa.", ["Helm"]),
        ("Opero K8s en producción.", ["Kubernetes"]),
        ("Experiencia con _Kubernetes_ y __Helm__.", ["Kubernetes", "Helm"]),
        ("I don't have hands-on experience with Kubernetes.", []),
        ("I have limited experience with Terraform.", []),
        ("I am not familiar with Helm but I am eager to learn Kubernetes.", []),
        ("Me gustaría aprender Kubernetes.", []),
        ("Mi experiencia con Kubernetes es limitada.", []),
        ("Me falta experiencia en Terraform.", []),
        ("Construí APIs con Express y Spark.", ["Express", "Spark"]),
        ("I have no experience with Kubernetes, but I'm eager to learn it.", []),
        ("I haven't used Terraform or Helm yet.", []),
        ("Aún no he usado Kubernetes en producción, pero lo estudio a diario.", []),
        ("No tengo experiencia con orquestadores, como Kubernetes.", []),
        ("Kubernetes, con el que no tengo experiencia.", []),
        ("I am writing to express my interest and spark ideas; una piedra angular.", []),
    ],
)
def test_claims_and_honest_gaps_in_common_sentences(doc: str, expected: list[str]) -> None:
    offer = "Kubernetes, Terraform, Helm, Express, Spark, Angular"
    assert find_ungrounded_terms(doc, "Python.", offer) == expected


@pytest.mark.parametrize(
    ("profile", "offer", "doc"),
    [
        ("PostgreSQL", "PostgreSQL y SQL", "Consultas SQL."),
        ("Postgres", "PostgreSQL", "Uso PostgreSQL."),
        ("Golang", "Go", "Servicios en Go."),
        ("react", "React", "Interfaces en React."),
        ("ReactJS y Node", "React y Node.js", "Interfaces en React y Node.js."),
        ("GitHub", "Git", "Uso Git a diario."),
    ],
)
def test_profile_synonyms_count_as_known(profile: str, offer: str, doc: str) -> None:
    assert find_ungrounded_terms(doc, profile, offer) == []


def test_multi_node_is_not_node_js() -> None:
    assert find_ungrounded_terms("Operé multi-node clusters.", "Python.", "Multi-node clusters") == []


def test_long_padding_does_not_block_the_page() -> None:
    started = time.monotonic()
    assert find_ungrounded_terms("Kafka" + " " * 20_000 + "b", "Python.", "Kafka") == ["Kafka"]
    assert time.monotonic() - started < 2
