"""El filtro, las búsquedas y los prompts sirven para cualquier puesto."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from jobradar.config import RESOURCE_DIR
from jobradar.generation.projects import build_project_proposals_messages
from jobradar.generation.writer import build_generation_messages
from jobradar.models import Job
from jobradar.profile.builder import ProfileSummary, build_profile_summary
from jobradar.profile.preferences import Preferences, SalaryConfig
from jobradar.scoring.prompts import build_batch_scoring_messages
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


_AUTHOR_VALUES = (
    "Valencia", "Informática", "AI Agents", "AI Engineer", "Empresa Actual", "Software", "FastAPI", "ingeniería", "body-shop",
)


def _write_profile(tmp_path: Path, prefs: str, cv: str = "Cinco años en una clínica.") -> Path:
    (tmp_path / "preferences.yaml").write_text(prefs, encoding="utf-8")
    (tmp_path / "cv.md").write_text(cv, encoding="utf-8")
    return tmp_path


def _scoring_prompt(prefs: Preferences, summary: ProfileSummary) -> str:
    return build_batch_scoring_messages([Job(id=1, title="Oferta", company="Acme", description="")], summary, prefs)[0]


def test_defaults_have_no_author_values() -> None:
    example = (RESOURCE_DIR / "config" / "preferences.example.yaml").read_text(encoding="utf-8")
    loaded = Preferences.model_validate(yaml.safe_load(example))
    for prefs in (Preferences(), loaded):
        assert prefs.target_roles == []
        assert prefs.locations.allowed_cities == []
        assert prefs.salary == SalaryConfig(current_gross_eur=0, min_target_gross_eur=0, three_year_goal_eur=0)
    texts = (Preferences().model_dump_json(), ProfileSummary(profile_hash="h").model_dump_json(), example)
    for text in texts:
        assert not [value for value in _AUTHOR_VALUES if value.lower() in text.lower()]


def test_prompts_read_well_with_an_empty_profile(tmp_path: Path) -> None:
    summary = build_profile_summary(_write_profile(tmp_path, "{}"))
    job = Job(id=1, title="Oferta", company="Acme", location="Bilbao", remote_type="onsite", description="")
    prompts = [
        _scoring_prompt(Preferences(), summary),
        "\n".join(build_generation_messages(job, summary, "gap_plan")),
        "\n".join(build_project_proposals_messages(summary, [], [])),
    ]
    for prompt in prompts:
        assert "Puesto actual: No indicado\n" in prompt
        assert ": \n" not in prompt
        assert "[]" not in prompt
        assert not [value for value in (*_AUTHOR_VALUES, "vLLM", "Staff Engineer") if value in prompt]
    # Sin sueldos no hay tramos: con ceros, toda oferta sería «>=0 EUR: 93-100»
    assert "0 EUR" not in prompts[0]
    assert "cualquier ciudad de España" in prompts[0]


def test_salary_bands_need_minimum_and_goal() -> None:
    summary = ProfileSummary(profile_hash="h")
    full = Preferences(salary=SalaryConfig(current_gross_eur=20000, min_target_gross_eur=30000, three_year_goal_eur=55000))
    assert ">=55000 EUR: 93-100" in _scoring_prompt(full, summary)
    partial = _scoring_prompt(Preferences(salary=SalaryConfig(min_target_gross_eur=30000)), summary)
    assert "93-100" not in partial
    assert "Mínimo objetivo: 30000 EUR/año" in partial
    assert "Salario actual: no indicado" in partial


def test_data_engineer_prompt_without_technologies_has_no_ai_interests(tmp_path: Path) -> None:
    summary = build_profile_summary(_write_profile(tmp_path, "target_roles: [Data Engineer]"))
    prompt = _scoring_prompt(Preferences(target_roles=["Data Engineer"]), summary)
    assert "Roles objetivo: Data Engineer" in prompt
    assert "AI Agents" not in prompt


def test_summary_follows_current_role_and_city(tmp_path: Path) -> None:
    assert build_profile_summary(_write_profile(tmp_path, "{}")).location == "No indicada"
    pdir = _write_profile(tmp_path, "anonymize: {keep_city: Bilbao, keep_current_role: Enfermera}")
    summary = build_profile_summary(pdir)
    assert (summary.current_role_company, summary.location) == ("Enfermera", "Bilbao")


def test_skills_include_wanted_technologies_present_in_cv(tmp_path: Path) -> None:
    prefs = "technologies: {want_more: [Figma, C, C++, .NET, python, Terraform]}"
    skills = build_profile_summary(_write_profile(tmp_path, prefs, cv="Uso Figma, C++, .NET y Python.")).skills
    assert skills == ["Python", "Figma", "C++", ".NET"]


def test_estate_agent_is_not_an_ai_agent(tmp_path: Path) -> None:
    cv = "Agente inmobiliario. Coordiné a seis agentes de la oficina."
    assert build_profile_summary(_write_profile(tmp_path, "{}", cv=cv)).skills == []
