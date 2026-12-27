"""El filtro, las búsquedas y los prompts sirven para cualquier puesto."""

from __future__ import annotations

import pytest

from jobradar.models import Job
from jobradar.profile.preferences import Preferences
from jobradar.scoring.prefilter import compute_prefilter_prefs_hash, evaluate_prefilter, matches_target_role


def _evaluate(title: str, *roles: str, description: str = "Descripción de la oferta.") -> tuple[bool, str | None]:
    job = Job(
        source="adzuna", dedup_key="k", title=title, company="Acme", location="Remote (Spain)",
        remote_type="remote", description=description,
    )
    return evaluate_prefilter(job, Preferences(target_roles=list(roles)))


@pytest.mark.parametrize(
    "role",
    [
        "React Frontend Developer", "DevOps Engineer", "Data Engineer", "Product Manager", "Enfermera",
        "Backend Engineer", "C++ Developer", "Diseñador gráfico", "Agente inmobiliario", "Automation Engineer",
        "Engineering Manager", "Senior Manager", "Security Engineer", "Account Executive", "Software Developer",
        "Marketing Manager", "Head of Sales", "Staff Engineer", "UI/UX Designer", ".NET Developer", "Contable",
        "AI Product Manager", "Azure DevOps Engineer",
    ],
)
def test_role_accepts_its_own_title(role: str) -> None:
    assert _evaluate(role, role) == (True, None)


@pytest.mark.parametrize(
    ("role", "title"),
    [
        ("Backend Engineer", "Back-end Developer (Python)"),
        ("Data Engineer", "Ingeniero/a de Datos"),
        ("Ingeniero de datos", "Senior Data Engineer"),
        ("Enfermera", "Enfermero/a"),
        ("Enfermero", "Enfermeras turno de noche"),
        ("Enfermera", "Registered Nurse"),
        ("Product Manager", "Senior Product Manager, Growth"),
        ("Diseñador gráfico", "Graphic Designer"),
        ("Diseñador/a gráfico/a", "Diseñadora Gráfica"),
        ("Desarrollador de software", "Software Engineer (Remote)"),
        ("Programador(a) Java", "Desarrolladores Java"),
        ("Frontend/Backend Developer", "Backend Developer"),
        ("Data Engineer / Data Analyst", "Analista de datos"),
        ("Senior/Lead Backend Engineer", "Backend Engineer"),
        ("Site Reliability Engineer", "SRE"),
        ("React Developer", "React.js Developer"),
    ],
)
def test_role_accepts_equivalent_titles(role: str, title: str) -> None:
    assert _evaluate(title, role) == (True, None)


@pytest.mark.parametrize(
    ("role", "title"),
    [
        ("Data Engineer", "Enfermera"),
        ("Data Engineer", "Staff Data Engineer"),
        ("Data Engineer", "Sales Data Analyst"),
        ("DevOps Engineer", "Staff DevOps Engineer"),
        ("Product Manager", "Product Designer"),
        ("Product Manager", "Director, Product Manager Team"),
        ("Software Developer", "Principal Software Engineer"),
        ("Software Developer", "Software Sales Executive"),
        ("Java Developer", "JavaScript Developer"),
        ("JavaScript Developer", "Java Developer"),
        ("C Developer", "C++ Developer"),
        ("C++ Developer", "C# Developer"),
        ("Senior/Lead Backend Engineer", "Senior Accountant"),
        ("Agente inmobiliario", "LLM Engineer"),
        ("Automation Engineer", "LLM Engineer"),
        # Las palabras del puesto no abren la puerta a otra especialidad o nivel
        ("AI Engineer", "Principal Engineer, AI"),
        ("AI Engineer", "Security Engineer, AI"),
        ("AI Engineer", "Product Manager, AI"),
        ("ML Engineer", "Principal ML Engineer"),
        ("AI", "AI Sales Executive"),
    ],
)
def test_role_rejects_other_titles(role: str, title: str) -> None:
    ok, reason = _evaluate(title, role, description="Build LLM agents with RAG and MCP.")
    assert ok is False
    assert reason


def test_rejection_reason_names_target_roles() -> None:
    assert _evaluate("Enfermera", "Data Engineer") == (False, "No coincide con tus puestos objetivo")


def test_ai_rules_only_open_for_ai_roles() -> None:
    desc = "Build LLM agents with RAG and MCP."
    assert _evaluate("Backend Engineer", "AI Engineer", description=desc)[0] is True
    assert _evaluate("Solutions Architect", "Agente inmobiliario", description=desc)[0] is False


@pytest.mark.parametrize("roles", [[], ["  "], ["++", "—"]])
def test_without_usable_roles_nothing_is_filtered_by_role(roles: list[str]) -> None:
    for title in ("Enfermera", "Senior Accountant", "Product Manager", "Sales Director"):
        assert _evaluate(title, *roles) == (True, None)


def test_blank_role_does_not_match_everything() -> None:
    assert matches_target_role("Enfermera", ["  ", "—", "Data Engineer"]) is False


def test_prefilter_hash_changes_with_target_roles() -> None:
    a, b = (compute_prefilter_prefs_hash(Preferences(target_roles=[r])) for r in ("Data Engineer", "Enfermera"))
    assert a != b
