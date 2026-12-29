"""Tests TDD para el prefiltro barato por reglas."""

from __future__ import annotations

from datetime import datetime, timedelta, UTC

import pytest

from jobradar.models import Job
from jobradar.profile.preferences import Preferences
from jobradar.profile.regions import regions_for
from jobradar.scoring.prefilter import compute_prefilter_prefs_hash, evaluate_prefilter


def _ai_prefs(**kwargs) -> Preferences:
    """Persona que busca IA y vive en Valencia."""
    defaults = {
        "target_roles": ["AI Engineer", "Applied AI Engineer"],
        "locations": {"allowed_cities": ["Valencia"]},
    }
    return Preferences(**{**defaults, **kwargs})


def _make_job(**kwargs) -> Job:
    defaults = {
        "source": "remoteok",
        "dedup_key": "acme|ai engineer|remote eu",
        "title": "AI Engineer (Python & Agents)",
        "company": "Acme AI",
        "location": "Remote (EU)",
        "remote_type": "remote",
        "description": "Build LLM agents in Python with MCP and RAG.",
    }
    defaults.update(kwargs)
    return Job(**defaults)


def test_prefilter_accepts_an_explicit_role_alias() -> None:
    prefs = Preferences(target_roles=["Administrativo"], role_aliases=["Auxiliar de oficina"])
    job = _make_job(title="Auxiliar de oficina", description="Gestión de archivos.")

    assert evaluate_prefilter(job, prefs) == (True, None)


@pytest.mark.parametrize(
    ("job_changes", "reason_fragment"),
    [
        ({"title": "Director de Auxiliar de oficina"}, "Nivel de mando"),
        ({"location": "Remote - US Only"}, "Ubicación"),
        ({"location": "Valencia", "remote_type": "onsite"}, "modalidad onsite"),
        ({"description": "Requiere turnos nocturnos."}, "Dealbreaker detectado"),
        ({"company": "BodyShop Corp"}, "blacklist"),
        ({"posted_at": datetime.now(UTC) - timedelta(days=31)}, "antigua"),
        ({"source": "greenhouse", "posted_at": datetime.now(UTC) - timedelta(days=91)}, "antigua"),
    ],
)
def test_prefilter_applies_exclusions_to_role_aliases(job_changes, reason_fragment) -> None:
    prefs = Preferences(
        target_roles=["Administrativo"],
        role_aliases=["Auxiliar de oficina"],
        locations={"allowed_cities": ["Valencia"], "remote_min_preference": "remote"},
        dealbreakers=["turnos nocturnos"],
        blacklist_companies=["BodyShop Corp"],
    )
    job = _make_job(**({"title": "Auxiliar de oficina", "description": "Gestión de archivos."} | job_changes))

    passed, reason = evaluate_prefilter(job, prefs)

    assert passed is False
    assert reason_fragment in (reason or "")


def test_ai_alias_enables_ai_title_exclusions() -> None:
    prefs = Preferences(target_roles=["Administrativo"], role_aliases=["AI Engineer"])

    assert evaluate_prefilter(_make_job(), prefs) == (True, None)
    passed, reason = evaluate_prefilter(_make_job(title="Staff AI Engineer"), prefs)
    assert passed is False
    assert "título" in (reason or "")


def test_prefilter_hash_changes_when_role_alias_changes() -> None:
    original = Preferences(target_roles=["Administrativo"])
    updated = Preferences(target_roles=["Administrativo"], role_aliases=["Auxiliar de oficina"])

    assert compute_prefilter_prefs_hash(original) != compute_prefilter_prefs_hash(updated)


def test_prefilter_rejects_blacklisted_company() -> None:
    prefs = _ai_prefs(blacklist_companies=["BodyShop Corp"])
    job = _make_job(company="BodyShop Corp")
    passed, reason = evaluate_prefilter(job, prefs)
    assert passed is False
    assert "blacklist" in (reason or "").lower()


def test_prefilter_rejects_onsite_outside_valencia() -> None:
    prefs = _ai_prefs()
    job = _make_job(location="Madrid (Presencial)", remote_type="onsite")
    passed, reason = evaluate_prefilter(job, prefs)
    assert passed is False
    assert "ubicación" in (reason or "").lower() or "presencial" in (reason or "").lower()


def test_prefilter_accepts_valencia_hybrid_and_remote_eu() -> None:
    prefs = _ai_prefs()
    ok1, _ = evaluate_prefilter(_make_job(location="Valencia, Spain", remote_type="hybrid"), prefs)
    ok2, _ = evaluate_prefilter(_make_job(location="Remote (EU)", remote_type="remote"), prefs)
    assert ok1 is True
    assert ok2 is True


def test_prefilter_rejects_unrelated_role_without_keywords() -> None:
    prefs = _ai_prefs()
    job = _make_job(
        company="Acme Corp",
        title="Senior Accountant",
        description="Manage payroll, invoices and SAP accounting.",
    )
    passed, reason = evaluate_prefilter(job, prefs)
    assert passed is False
    assert "clave" in (reason or "").lower()


def test_prefilter_rejects_us_only_remote_and_respects_eu_flag() -> None:
    prefs = _ai_prefs()
    ok_us, _ = evaluate_prefilter(_make_job(location="Remote - US Only", remote_type="remote"), prefs)
    ok_sf, _ = evaluate_prefilter(_make_job(location="San Francisco, CA", remote_type="remote"), prefs)
    assert ok_us is False
    assert ok_sf is False

    spain_only_prefs = _ai_prefs(
        locations={"allowed_cities": ["Valencia"], "allow_remote_spain": True, "allow_remote_eu": False}
    )
    ok_es, _ = evaluate_prefilter(_make_job(location="Remote (Spain)", remote_type="remote"), spain_only_prefs)
    ok_eu, _ = evaluate_prefilter(_make_job(location="Remote (EU)", remote_type="remote"), spain_only_prefs)
    assert ok_es is True
    assert ok_eu is False


def test_prefilter_rejects_fake_worldwide_with_us_headquarters_and_non_eng_titles() -> None:
    prefs = _ai_prefs()
    fake_global = _make_job(
        location="Anywhere in the World",
        remote_type="remote",
        description="Headquarters: Remote-USA. Build LLM agents and RAG in Python.",
    )
    ok_fake, reason_fake = evaluate_prefilter(fake_global, prefs)
    assert ok_fake is False
    assert "falso remoto" in (reason_fake or "").lower()

    sales_role = _make_job(
        title="Strategic Account Executive, EMEA",
        location="Europe",
        remote_type="remote",
        description="Sell our AI agent platform to enterprise clients.",
    )
    ok_sales, _ = evaluate_prefilter(sales_role, prefs)
    assert ok_sales is False

    staff_role = _make_job(
        title="Staff Software Engineer, AI Platform",
        location="Remote (EU)",
        remote_type="remote",
    )
    ok_staff, _ = evaluate_prefilter(staff_role, prefs)
    assert ok_staff is False


def test_prefilter_accepts_europe_unknown_remote_and_rejects_weak_keyword_noise() -> None:
    prefs = _ai_prefs()
    eu_unknown = _make_job(
        title="Software Engineer - AI/ML",
        location="Europe",
        remote_type="unknown",
        description="Build RAG, Python and LLM pipelines.",
    )
    ok_eu, _ = evaluate_prefilter(eu_unknown, prefs)
    assert ok_eu is True

    weak_noise = _make_job(
        title="Operations Specialist",
        location="Remote",
        remote_type="remote",
        description="Work alongside customer support agents and modern AI tools.",
    )
    ok_noise, _ = evaluate_prefilter(weak_noise, prefs)
    assert ok_noise is False


def test_prefilter_recognizes_ue_in_spanish_only_as_location() -> None:
    prefs = _ai_prefs()
    spain_only = _ai_prefs(
        locations={"allowed_cities": ["Valencia"], "allow_remote_spain": True, "allow_remote_eu": False}
    )
    for remote_type in ("remote", "unknown"):
        for location in ("Remoto UE", "Remoto (UE)", "Unión Europea", "Union Europea"):
            job = _make_job(location=location, remote_type=remote_type)
            assert evaluate_prefilter(job, prefs) == (True, None), (location, remote_type)
            assert evaluate_prefilter(job, spain_only)[0] is False, (location, remote_type)

        for location in (
            "Fuera de la UE", "Fuera de UE", "Remoto (no UE)", "Fuera de la Unión Europea",
            "Remoto USA", "Reino Unido", "Venezuela",
        ):
            job = _make_job(location=location, remote_type=remote_type)
            assert evaluate_prefilter(job, prefs)[0] is False, (location, remote_type)

        # En un título, UE suele ser Unreal Engine: no convierte un solo país en remoto europeo
        unreal = _make_job(title="AI Engineer (UE / Unreal)", location="Germany", remote_type=remote_type)
        assert evaluate_prefilter(unreal, prefs)[0] is False


def test_prefilter_rejects_jobs_older_than_30_days_and_accepts_recent() -> None:
    prefs = _ai_prefs(max_age_days=30)
    now = datetime.now(UTC)

    recent_job = _make_job(posted_at=now - timedelta(days=10))
    ok_recent, reason_recent = evaluate_prefilter(recent_job, prefs)
    assert ok_recent is True
    assert reason_recent is None

    old_job = _make_job(posted_at=now - timedelta(days=31))
    ok_old, reason_old = evaluate_prefilter(old_job, prefs)
    assert ok_old is False
    assert "antigua" in (reason_old or "").lower()

    # Si max_age_days es None, desactiva el filtro de antigüedad
    no_limit_prefs = _ai_prefs(max_age_days=None)
    ok_unlimited, _ = evaluate_prefilter(old_job, no_limit_prefs)
    assert ok_unlimited is True

    # Sin posted_at, usa fetched_at como referencia
    old_fetched = _make_job(posted_at=None, fetched_at=now - timedelta(days=45))
    ok_old_fetched, _ = evaluate_prefilter(old_fetched, prefs)
    assert ok_old_fetched is False


def test_prefilter_accepts_pan_eu_multi_country_remote_and_ats_max_age() -> None:
    prefs = _ai_prefs(max_age_days=30, ats_max_age_days=90)
    now = datetime.now(UTC)

    n8n_fde = _make_job(
        source="ashby:n8n",
        title="Forward Deployed Engineer - EMEA",
        company="n8n",
        location=(
            "Germany; Bosnia; Norway; Estonia; Latvia; Slovenia; Netherlands; Hungary; "
            "Portugal; Poland; Austria; Finland; Ireland; United Kingdom"
        ),
        remote_type="remote",
        description="Build AI agents, n8n workflows and Python integrations for enterprise customers.",
        posted_at=now - timedelta(days=35),
    )
    ok_fde, reason_fde = evaluate_prefilter(n8n_fde, prefs)
    assert ok_fde is True, reason_fde

    # ATS demasiado antigua (> 90 días) sigue descartándose
    stale_ats = _make_job(source="ashby:n8n", posted_at=now - timedelta(days=120))
    ok_stale, _ = evaluate_prefilter(stale_ats, prefs)
    assert ok_stale is False

    # Remoto restringido a un solo país UE (no España) sigue descartándose
    germany_only = _make_job(location="Germany (Remote)", remote_type="remote")
    ok_de, _ = evaluate_prefilter(germany_only, prefs)
    assert ok_de is False


def test_prefilter_accepts_comunidad_valenciana_cities_accent_insensitive() -> None:
    prefs = _ai_prefs(
        locations={
            "allowed_cities": ["Valencia", "Alicante", "Castellón", "Elche"],
            "allow_remote_spain": True,
            "allow_remote_eu": True,
        }
    )
    ok_ali, _ = evaluate_prefilter(_make_job(location="Alicante, Spain", remote_type="hybrid"), prefs)
    ok_cas, _ = evaluate_prefilter(_make_job(location="Castellon de la Plana", remote_type="onsite"), prefs)
    ok_vlc, _ = evaluate_prefilter(_make_job(location="València, Spain", remote_type="hybrid"), prefs)
    assert ok_ali is True
    assert ok_cas is True
    assert ok_vlc is True


def test_prefilter_rejects_non_ai_python_and_company_boilerplate_noise() -> None:
    prefs = _ai_prefs()

    linux_python = _make_job(
        company="Canonical",
        title="Ubuntu Linux Kernel Engineer - Silicon Enablement",
        description="Develop kernel drivers and Python automation scripts for Ubuntu.",
    )
    assert evaluate_prefilter(linux_python, prefs)[0] is False

    n8n_non_tech = _make_job(
        company="n8n",
        title="Renewals Manager - Remote",
        description="n8n is the AI workflow orchestration platform. Manage enterprise renewals.",
    )
    assert evaluate_prefilter(n8n_non_tech, prefs)[0] is False

    n8n_security = _make_job(
        company="n8n",
        title="Sr Security Engineer | Remote | Europe",
        description="n8n is the AI workflow orchestration platform. Secure cloud infrastructure.",
    )
    assert evaluate_prefilter(n8n_security, prefs)[0] is False

    eleven_payments = _make_job(
        company="ElevenLabs",
        title="Full-Stack Engineer (Backend Leaning) - Payments Engineering",
        description="ElevenLabs is an AI voice company. Own Stripe billing and payment flows in Python.",
    )
    assert evaluate_prefilter(eleven_payments, prefs)[0] is False

    contact_center = _make_job(
        company="Cabify",
        title="Agente de Contact Center",
        location="Valencia, Spain",
        remote_type="hybrid",
        description="Atención al cliente telefónica y gestión de incidencias.",
    )
    assert evaluate_prefilter(contact_center, prefs)[0] is False

    hn_noise = _make_job(
        source="hn_hiring",
        company="SEEKING WORK",
        title="AI / Software Engineer",
        description="Looking for freelance AI work.",
    )
    assert evaluate_prefilter(hn_noise, prefs)[0] is False


def test_prefilter_accepts_azure_power_platform_copilot_studio_mcp_and_lowcode_agents() -> None:
    prefs = _ai_prefs()

    cases = [
        _make_job(
            title="Consultor Power Platform y Copilot Studio",
            location="Valencia, Spain",
            remote_type="hybrid",
            description="Desarrollo de agentes conversacionales en Copilot Studio y Power Automate.",
        ),
        _make_job(
            title="Azure AI Engineer",
            location="Remote (Spain)",
            remote_type="remote",
            description="Despliegue de modelos en Azure OpenAI y Azure AI Foundry.",
        ),
        _make_job(
            title="Especialista en Automatización n8n y Agentes IA",
            location="Remote (EU)",
            remote_type="remote",
            description="Orquestación de agentes low-code con n8n, MCP y APIs.",
        ),
        _make_job(
            title="Low-Code AI Automation Specialist",
            location="Remote (EU)",
            remote_type="remote",
            description="Build autonomous agents with Make.com, n8n and LLM APIs.",
        ),
        _make_job(
            title="MCP & AI Agents Developer",
            location="Remote (Spain)",
            remote_type="remote",
            description="Build Model Context Protocol servers and multi-agent workflows.",
        ),
    ]
    for job in cases:
        ok, reason = evaluate_prefilter(job, prefs)
        assert ok is True, f"Expected {job.title} to pass, got: {reason}"


def test_prefilter_allows_ai_engineer_in_business_verticals_and_respects_negated_dealbreakers() -> None:
    prefs = _ai_prefs(dealbreakers=["presencial"])
    for title in [
        "AI Engineer, Finance",
        "Legal AI Engineer",
        "Senior AI Engineer (Sales Automation)",
    ]:
        ok, reason = evaluate_prefilter(
            _make_job(
                title=title,
                location="Remote (EU)",
                remote_type="remote",
                description="Trabajo 100% remoto, sin presencialidad; Python, LLM, RAG, MCP.",
            ),
            prefs,
        )
        assert ok is True, f"Expected {title} to pass, got: {reason}"

    # Pero un rol puro de ventas o finanzas sin ser ingeniero IA sigue bloqueado
    ok_sales, _ = evaluate_prefilter(
        _make_job(title="Account Executive - AI", location="Remote (EU)", remote_type="remote"),
        prefs,
    )
    assert ok_sales is False


def test_prefilter_respects_remote_min_preference_remote() -> None:
    from jobradar.profile.preferences import LocationsConfig

    prefs = _ai_prefs(locations=LocationsConfig(allowed_cities=["Valencia"], remote_min_preference="remote"))
    ok_hybrid, _ = evaluate_prefilter(_make_job(location="Valencia", remote_type="hybrid"), prefs)
    ok_remote, _ = evaluate_prefilter(_make_job(location="Remote (Spain)", remote_type="remote"), prefs)
    assert ok_hybrid is False
    assert ok_remote is True


def test_province_names_cover_their_municipalities() -> None:
    assert regions_for(["gerona"]) == {"cataluna"}
    assert regions_for(["Palamós"]) == set()
    job = Job(source="feinaactiva", dedup_key="k", title="AI Engineer", company="No indicada",
              location="Palamós, Girona, España", remote_type="onsite", description="Descripción de la oferta.")
    assert evaluate_prefilter(job, _ai_prefs(locations={"allowed_cities": ["Gerona"]}))[0]
    assert not evaluate_prefilter(job, _ai_prefs(locations={"allowed_cities": ["Madrid"]}))[0]


def test_leon_does_not_accept_the_rest_of_castilla_y_leon() -> None:
    from jobradar.profile.preferences import LocationsConfig

    prefs = _ai_prefs(locations=LocationsConfig(allowed_cities=["León"]))
    for location, ok in (("Valladolid, Castilla y León", False), ("Burgos, Castilla y León, España", False),
                         ("León, Castilla y León, España", True)):
        job = Job(source="x", dedup_key="x", title="AI Engineer", company="C", location=location, remote_type="onsite")
        assert evaluate_prefilter(job, prefs)[0] is ok, location
