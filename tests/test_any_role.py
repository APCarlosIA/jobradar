"""El filtro, las búsquedas y los prompts sirven para cualquier puesto."""

from __future__ import annotations

import json
import re
from pathlib import Path
from unittest.mock import MagicMock

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

import jobradar.db as db_mod
from jobradar.config import RESOURCE_DIR, get_settings
from jobradar.generation.projects import build_project_proposals_messages
from jobradar.generation.writer import build_generation_messages
from jobradar.models import GeneratedDoc, Job
from jobradar.profile.builder import ProfileSummary, build_profile_summary
from jobradar.profile.preferences import Preferences, SalaryConfig, load_preferences, search_queries, search_terms
from jobradar.scoring.prompts import build_batch_scoring_messages
from jobradar.scoring.prefilter import compute_prefilter_prefs_hash, evaluate_prefilter, matches_target_role, run_prefilter
from jobradar.sources.adzuna import AdzunaSource
from jobradar.sources.hackernews import HackerNewsHiringSource
from jobradar.sources.infojobs import InfoJobsSource
from jobradar.sources.jobicy import JobicySource
from jobradar.sources.jooble import JoobleSource
from jobradar.sources.jsearch import JSearchSource
from jobradar.sources.workingnomads import WorkingNomadsSource
from jobradar.web import refresh_manager, scheduler
from jobradar.web.app import create_app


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
        ("Dependiente", "Dependienta"),
        ("Dependienta", "Dependientes de tienda"),
        ("Asistente administrativo", "Asistenta administrativa"),
        ("Jefe de cocina", "Jefa de cocina"),
        # Las profesiones que descarta la lista de IA no afectan a otros puestos
        ("Contable", "Contable - Payroll"),
        ("Contable", "Contable y Controller"),
        ("Administrativo", "Administrativo Customer Service"),
        ("React Developer", "React Native Mobile Engineer"),
        ("Cloud Engineer", "Cloud DevOps Engineer"),
        ("Data Engineer", "Data Engineer, Sales"),
        ("Head of Product", "Head of Product, Growth"),
        ("Engineering Manager", "Senior Engineering Manager"),
    ],
)
def test_role_accepts_equivalent_titles(role: str, title: str) -> None:
    assert _evaluate(title, role) == (True, None)


@pytest.mark.parametrize(
    ("role", "title"),
    [
        ("Data Engineer", "Enfermera"),
        ("Data Engineer", "Staff Data Engineer"),
        ("Data Engineer", "Principal Data Engineer"),
        ("Data Engineer", "Nurse, start date January"),
        ("Scala Developer", "Account Executive, Scale"),
        ("Data Engineer", "Director of Data"),
        ("Data Engineer", "Head of Data"),
        ("Data Engineer", "VP Data"),
        ("Data Engineer", "Chief Data Officer"),
        ("Data Engineer", "Senior Manager, Data"),
        ("Data Engineer", "Engineering Manager - Data"),
        ("Data Engineer", "Distinguished Data Engineer"),
        ("Enfermera", "Directora de Enfermeras"),
        ("Backend Engineer", "Principal Backend Engineer"),
        ("Engineering Manager", "Director, Engineering Manager Team"),
        ("DevOps Engineer", "Staff DevOps Engineer"),
        ("Product Manager", "Product Designer"),
        ("Product Manager", "Director, Product Manager Team"),
        ("Software Developer", "Principal Software Engineer"),
        ("Software Developer", "Software Sales Executive"),
        ("Java Developer", "JavaScript Developer"),
        ("Software/Data Engineer", "Software Sales Executive"),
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


def test_mixed_roles_use_their_own_exclusions() -> None:
    roles = ("AI Engineer", "Contable")
    assert _evaluate("Contable - Payroll", *roles) == (True, None)
    assert _evaluate("AI Contable - Payroll", *roles) == (True, None)
    assert _evaluate("Payroll AI Engineer", *roles)[0] is False
    assert _evaluate("Payroll AI Engineer", "AI Engineer / Contable")[0] is False
    assert _evaluate("Contable - Payroll", "AI Engineer / Contable") == (True, None)


def test_ai_rules_only_open_for_ai_roles() -> None:
    desc = "Build LLM agents with RAG and MCP."
    assert _evaluate("Backend Engineer", "AI Engineer", description=desc)[0] is True
    assert _evaluate("Solutions Architect", "Agente inmobiliario", description=desc)[0] is False


@pytest.mark.parametrize("roles", [[], ["  "], ["++", "—"]])
def test_without_usable_roles_nothing_is_filtered_by_role(roles: list[str]) -> None:
    for title in ("Enfermera", "Senior Accountant", "Product Manager", "Sales Director"):
        assert _evaluate(title, *roles) == (True, None)


def test_roles_without_text_are_dropped() -> None:
    assert Preferences(target_roles=[" ", "—", "Data Engineer"]).target_roles == ["Data Engineer"]


def test_blank_role_does_not_match_everything() -> None:
    assert matches_target_role("Enfermera", ["  ", "—", "Data Engineer"]) is False


def test_prefilter_hash_changes_with_target_roles() -> None:
    a, b = (compute_prefilter_prefs_hash(Preferences(target_roles=[r])) for r in ("Data Engineer", "Enfermera"))
    assert a != b


# Ni ciudad, ni puesto, ni tecnología por defecto: los pone cada persona
_SPECIFIC_VALUES = (
    "Madrid", "Barcelona", "Valencia", "Sevilla", "Engineer", "Software", "Informática", "ingeniería",
    "Python", "FastAPI", "AI Agents",
)


def _write_profile(tmp_path: Path, prefs: str, cv: str = "Cinco años en una clínica.") -> Path:
    (tmp_path / "preferences.yaml").write_text(prefs, encoding="utf-8")
    (tmp_path / "cv.md").write_text(cv, encoding="utf-8")
    return tmp_path


def _scoring_prompt(prefs: Preferences, summary: ProfileSummary) -> str:
    return build_batch_scoring_messages([Job(id=1, title="Oferta", company="Acme", description="")], summary, prefs)[0]


def test_defaults_have_no_city_role_or_technology() -> None:
    example = (RESOURCE_DIR / "config" / "preferences.example.yaml").read_text(encoding="utf-8")
    loaded = Preferences.model_validate(yaml.safe_load(example))
    for prefs in (Preferences(), loaded):
        assert prefs.target_roles == []
        assert prefs.locations.allowed_cities == []
        assert prefs.salary == SalaryConfig(current_gross_eur=0, min_target_gross_eur=0, three_year_goal_eur=0)
    texts = (Preferences().model_dump_json(), ProfileSummary(profile_hash="h").model_dump_json(), example)
    for text in texts:
        assert not [value for value in _SPECIFIC_VALUES if value.lower() in text.lower()]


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
        assert not [value for value in (*_SPECIFIC_VALUES, "vLLM") if value in prompt]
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


@pytest.mark.parametrize("minimum", [1, 2, 3, 1000, 29999, 30000, 45000, 60000])
@pytest.mark.parametrize("goal", [1, 2, 4, 1200, 30000, 30001, 30002, 45000, 46153, 46155, 55000, 90000])
def test_salary_bands_are_ordered_without_gaps(minimum: int, goal: int) -> None:
    prefs = Preferences(salary=SalaryConfig(min_target_gross_eur=minimum, three_year_goal_eur=goal))
    line = next(ln for ln in _scoring_prompt(prefs, ProfileSummary(profile_hash="h")).splitlines() if "93-100" in ln)
    below, *middle, above = re.findall(r"(?:<|>=)?\d+(?:-\d+)? EUR(?=:)", line)
    expected = int(re.search(r"\d+", below).group())
    for band in middle:
        start, end = map(int, band.removesuffix(" EUR").split("-"))
        assert start == expected and end >= start, line
        expected = end + 1
    assert above == f">={expected} EUR" and expected == max(minimum, goal), line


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


def test_profile_hash_includes_current_role_and_city(tmp_path: Path) -> None:
    hashes = {
        build_profile_summary(_write_profile(tmp_path, f"anonymize: {anonymize}")).profile_hash
        for anonymize in ("{}", "{keep_city: Bilbao}", "{keep_current_role: Enfermera}")
    }
    assert len(hashes) == 3


def test_skills_include_wanted_technologies_present_in_cv(tmp_path: Path) -> None:
    prefs = "technologies: {want_more: [Figma, C, C++, .NET, python, Terraform]}"
    skills = build_profile_summary(_write_profile(tmp_path, prefs, cv="Uso Figma, C++, .NET y Python.")).skills
    assert skills == ["Python", "Figma", "C++", ".NET"]


def test_estate_agent_is_not_an_ai_agent(tmp_path: Path) -> None:
    cv = "Agente inmobiliario. Coordiné a seis agentes de la oficina."
    assert build_profile_summary(_write_profile(tmp_path, "{}", cv=cv)).skills == []


def test_search_terms_puts_roles_first_without_duplicates() -> None:
    prefs = Preferences(
        target_roles=["Enfermero/a", " ", "—", "enfermero", "Backend / Data Engineer", "UI/UX Designer"],
        technologies={"want_more": ["Python", "C++", "enfermero"]},
    )
    assert search_terms(prefs, 10) == [
        "Enfermero", "Backend", "Data Engineer", "UI Designer", "UX Designer", "Python", "C++",
    ]
    assert search_terms(prefs, 2) == ["Enfermero", "Backend"]
    assert search_terms(Preferences(technologies={"want_more": ["Python"]})) == []


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        ("Data Engineer/Data Analyst", ["Data Engineer", "Data Analyst"]),
        ("Frontend/Backend Developer", ["Frontend Developer", "Backend Developer"]),
        ("Diseñador UI/UX", ["Diseñador UI", "Diseñador UX"]),
        ("Senior/Lead Backend Engineer", ["Senior Backend Engineer", "Lead Backend Engineer"]),
    ],
)
def test_slashes_are_searched_as_alternatives(role: str, expected: list[str]) -> None:
    assert search_terms(Preferences(target_roles=[role])) == expected


def test_jsearch_sends_every_form_of_the_role_in_few_requests(sent: list[dict]) -> None:
    _save_prefs(
        "target_roles: [Enfermera, Nurse, Enfermera UCI]\n"
        "locations: {allowed_cities: [Málaga, Bilbao, Vigo]}\ntechnologies: {want_more: [Excel]}\n"
    )
    JSearchSource().fetch()
    roles = "Enfermera OR Nurse OR Enfermera UCI"
    assert [params["query"] for params in sent] == [f"{roles} {place}" for place in ("Spain", "Málaga", "Bilbao")]


def test_search_queries_mix_nationwide_and_cities() -> None:
    prefs = Preferences(
        target_roles=["Enfermera", "Nurse"], locations={"allowed_cities": ["Málaga", "Bilbao", "Vigo"]},
    )
    assert search_queries(prefs, 5) == [
        ("Enfermera", ""), ("Enfermera", "Málaga"), ("Nurse", ""), ("Enfermera", "Bilbao"),
    ]
    assert search_queries(Preferences(locations={"allowed_cities": ["Bilbao"]}), 5) == []


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    """Captura las peticiones de las fuentes sin salir a la red."""
    for name in ("ADZUNA_APP_ID", "ADZUNA_APP_KEY", "JOOBLE_API_KEY", "INFOJOBS_CLIENT_ID", "INFOJOBS_CLIENT_SECRET", "RAPIDAPI_KEY"):
        monkeypatch.setenv(name, "test-key")
    get_settings.cache_clear()
    monkeypatch.setattr("jobradar.sources.base.RateLimiter.wait", lambda self: None)
    requests: list[dict] = []

    def _capture(url, *, params=None, json=None, **_kw):
        requests.append(params or json)
        return MagicMock(json=lambda: {})

    monkeypatch.setattr(httpx, "get", _capture)
    monkeypatch.setattr(httpx, "post", _capture)
    return requests


def _save_prefs(text: str) -> None:
    (get_settings().profile_dir / "preferences.yaml").write_text(text, encoding="utf-8")


SEARCH_SOURCES = [(AdzunaSource, 5), (JoobleSource, 5), (InfoJobsSource, 4), (JSearchSource, 3)]


@pytest.mark.parametrize(("source", "max_requests"), SEARCH_SOURCES)
def test_sources_search_the_requested_roles(source, max_requests: int, sent: list[dict]) -> None:
    _save_prefs(
        "target_roles: [Data Engineer, Ingeniero de datos, Analytics Engineer, ETL Developer]\n"
        "locations: {allowed_cities: [Bilbao]}\n"
        "technologies: {want_more: [Spark]}\n"
        "anonymize: {candidate_name: Ana Prueba, keep_city: Getxo, keep_current_role: Analista en Acme}\n"
    )
    source().fetch()
    assert 1 <= len(sent) <= max_requests
    text = json.dumps(sent, ensure_ascii=False)
    assert "Data Engineer" in text
    assert source is InfoJobsSource or "Bilbao" in text
    for forbidden in ("Valencia", "valencia", "n8n", "Power Platform", "Ana", "Getxo", "Acme"):
        assert forbidden not in text.replace("Analytics", "").replace("Analista de", "")


@pytest.mark.parametrize("source", [source for source, _ in SEARCH_SOURCES])
def test_search_sources_send_nothing_without_roles(source, sent: list[dict]) -> None:
    _save_prefs("technologies: {want_more: [Python]}\nlocations: {allowed_cities: [Bilbao]}\n")
    assert source().fetch() == []
    assert sent == []


def test_adzuna_keeps_results_when_one_query_fails(sent: list[dict], monkeypatch: pytest.MonkeyPatch) -> None:
    _save_prefs("target_roles: [Enfermera, Nurse]\nmax_age_days: 15\n")
    offer = {"id": "1", "title": "Enfermera", "company": {"display_name": "Clínica"}}

    def _get(_url, *, params, **_kw):
        sent.append(params)
        if params["what"] == "Nurse":
            raise httpx.ConnectError("sin red")
        return MagicMock(json=lambda: {"results": [offer, offer]})

    monkeypatch.setattr(httpx, "get", _get)
    source = AdzunaSource()
    assert [job.title for job in source.fetch()] == ["Enfermera"]
    assert source.last_errors == ["adzuna:Nurse (ConnectError)"]
    assert {params["max_days_old"] for params in sent} == {15}


def test_jobicy_tags_follow_the_roles(sent: list[dict]) -> None:
    _save_prefs("target_roles: [Product Manager]\n")
    JobicySource().fetch()
    assert [params.get("tag") for params in sent] == [None, None, "Product Manager"]


@pytest.mark.parametrize(
    ("roles", "expected"),
    [
        ("[Product Designer]", ["Product Designer"]),
        ("[Software Engineer]", []),
        ("[AI Engineer]", ["AI / Software Engineer"]),
        ("[]", ["Product Designer", "Puesto sin indicar"]),
    ],
)
def test_hackernews_keeps_offers_for_the_roles(roles: str, expected: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    _save_prefs(f"target_roles: {roles}\n")
    posts = ["Acme | Product Designer | Remote (EU)<p>Figma.</p>", "Beta | Remote (EU)<p>LLM agents.</p>"]
    children = [{"id": i, "text": text} for i, text in enumerate(posts, 1)]
    payload = {"hits": [{"objectID": "1"}], "children": children}
    monkeypatch.setattr(httpx, "get", lambda *a, **kw: MagicMock(json=lambda: payload))
    assert [job.title for job in HackerNewsHiringSource().fetch()] == expected


def test_workingnomads_leaves_the_role_filter_to_the_prefilter(monkeypatch: pytest.MonkeyPatch) -> None:
    _save_prefs("target_roles: [Diseñador gráfico]\n")
    items = [
        {"title": title, "category_name": "Design", "company_name": "Acme", "url": f"https://example.com/{i}"}
        for i, title in enumerate(("Graphic Designer", "Copywriter"))
    ]
    monkeypatch.setattr(httpx, "get", lambda *a, **kw: MagicMock(json=lambda: items))
    assert [job.title for job in WorkingNomadsSource().fetch()] == ["Graphic Designer", "Copywriter"]


def test_web_forms_do_not_suggest_specific_values(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'web.db'}")
    get_settings.cache_clear()
    monkeypatch.setattr(db_mod, "_engine", None)
    monkeypatch.setattr(db_mod, "_SessionLocal", None)
    _save_prefs("{}")
    with TestClient(create_app()) as client:
        for path in ("/manual", "/profile"):
            html = client.get(path).text
            assert not [value for value in ("Madrid", "Barcelona", "Valencia", "Engineer", "Código y agentes") if value in html]
        assert "varias formas" in html
        assert "Sin ciudades solo pasan ofertas en remoto" in html
        assert "Trabajo que quieres" in html

        client.post("/manual", data={"title": "Enfermera", "company": "Clínica", "description": "Turno de noche"})
        with db_mod.get_session_factory()() as db:
            assert db.query(Job).filter_by(company="Clínica").one().location == "Remoto"

        # Sueldos en blanco = no indicados, sin cifras por defecto
        saved = client.post(
            "/profile",
            data={"candidate_name": "Ana Prueba", "target_roles": "Enfermera", "current_gross_eur": ""},
            follow_redirects=False,
        )
        assert saved.status_code == 303
        assert load_preferences().salary == SalaryConfig()


@pytest.mark.parametrize("path", ["scheduler", "refresh"])
def test_role_change_reaches_stored_offers(path: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'roles.db'}")
    get_settings.cache_clear()
    monkeypatch.setattr(db_mod, "_engine", None)
    monkeypatch.setattr(db_mod, "_SessionLocal", None)
    db_mod.init_db(get_settings().database_url)
    incoming: list[tuple[str, str]] = []

    def _ingest(db, **_kw) -> list:
        for title, source in incoming:
            job = Job(
                source=source, dedup_key=title, title=title, company="Acme", location="Remote (Spain)",
                remote_type="remote", description="", scoring_status="pending_prefilter",
            )
            db.add(job)
        db.commit()
        incoming.clear()
        return []

    module = scheduler if path == "scheduler" else refresh_manager
    monkeypatch.setattr(module, "run_ingestion", _ingest)

    def refresh(role: str, *new: tuple[str, str]) -> tuple[dict[str, str], str]:
        incoming.extend(new)
        _save_prefs(f"target_roles: [{role}]\n")
        message = ""
        if path == "scheduler":
            scheduler.run_scheduled_refresh()
        else:
            manager = refresh_manager.RefreshManager()
            manager._run_worker()
            message = manager.get_state().message or ""
        with db_mod.get_session_factory()() as db:
            return {job.title: job.scoring_status for job in db.query(Job)}, message

    refresh("Data Engineer", ("Data Engineer", "adzuna"), ("Enfermera", "adzuna"))
    statuses, message = refresh("Enfermera", ("Enfermera UCI", "fixture:demo"))
    assert statuses == {"Data Engineer": "filtered_out", "Enfermera": "pending_score", "Enfermera UCI": "pending_score"}
    assert path == "scheduler" or "(2 listas para puntuar, 1 filtradas" in message

    # Sin cambios en las preferencias también se procesan las ofertas nuevas, y solo ellas cuentan
    statuses, message = refresh("Enfermera", ("Enfermera de noche", "adzuna"), ("Camarero", "adzuna"))
    assert (statuses["Enfermera de noche"], statuses["Camarero"]) == ("pending_score", "filtered_out")
    assert path == "scheduler" or "(1 listas para puntuar, 1 filtradas" in message


def _stored_offer(key: str, title: str, status: str, **extra) -> Job:
    return Job(
        source="adzuna", dedup_key=key, title=title, company="Acme", location="Remote (Spain)",
        remote_type="remote", description="", scoring_status=status, **extra,
    )


def test_recheck_counts_only_offers_that_change(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'counts.db'}"
    db_mod.init_db(db_url)
    with db_mod.get_session_factory(db_url)() as db:
        restored = _stored_offer("restored", "Enfermera", "filtered_out", score_total=70.0)
        db.add_all([
            _stored_offer("scored", "Enfermera", "scored", score_total=80.0),
            _stored_offer("pending", "Enfermera", "pending_score"),
            _stored_offer("filtered", "Camarero", "filtered_out"),
            restored,
        ])
        db.commit()
        # La recuperada ya tiene nota: vuelve a `scored` y no está «lista para puntuar»
        assert run_prefilter(db, Preferences(target_roles=["Enfermera"]), recheck_existing=True) == (0, 0)
        assert restored.scoring_status == "scored"


def test_recheck_keeps_offers_already_handled(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'handled.db'}"
    db_mod.init_db(db_url)
    handled = {
        **{state: {"kanban_status": state} for state in ("interesante", "aplicada", "entrevista", "descartada")},
        "notas": {"notes": "Llamar el lunes"},
        "documentos": {"generated_docs": [GeneratedDoc(doc_type="cover_letter", content_md="Hola", provider="fake")]},
    }
    with db_mod.get_session_factory(db_url)() as db:
        db.add_all(_stored_offer(key, "Camarero", "scored", score_total=80.0, **extra) for key, extra in handled.items())
        db.add(_stored_offer("descartada-filtrada", "Enfermera", "filtered_out", kanban_status="descartada"))
        db.add(_stored_offer("notas en blanco", "Camarero", "scored", score_total=80.0, notes=" \n"))
        db.add(_stored_offer("nueva con notas", "Enfermera", "pending_prefilter", notes="Ver"))
        db.commit()
        assert run_prefilter(db, Preferences(target_roles=["Enfermera"]), recheck_existing=True) == (1, 1)
        assert {job.dedup_key: job.scoring_status for job in db.query(Job)} == {
            **dict.fromkeys(handled, "scored"),
            "descartada-filtrada": "filtered_out",
            "notas en blanco": "filtered_out",
            "nueva con notas": "pending_score",
        }
