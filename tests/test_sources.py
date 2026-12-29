"""Tests unitarios de normalización de fuentes y Himalayas."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import httpx
import pytest
from jobradar.sources.adzuna import AdzunaSource
from jobradar.config import get_settings
from jobradar.db import get_engine, get_session_factory, init_db
from jobradar.ingestion.enrich import enrich_descriptions
from jobradar.ingestion.pipeline import run_ingestion
from jobradar.models import Job
from jobradar.profile.preferences import load_preferences
from jobradar.sources.ats import ATSSource
from jobradar.sources.base import RawJob, clean_html
from jobradar.sources.hackernews import HackerNewsHiringSource
from jobradar.sources.himalayas import HimalayasSource
from jobradar.sources.workingnomads import WorkingNomadsSource
from jobradar.sources.infojobs import InfoJobsSource
from jobradar.sources.jobicy import JobicySource
from jobradar.sources.jooble import JoobleSource
from jobradar.sources.jsearch import JSearchSource
from jobradar.sources.regional import CastillaLeonSource, CataluniaSource
from jobradar.sources.weworkremotely import WeWorkRemotelySource


def test_raw_job_coerces_float_and_string_salaries() -> None:
    job = RawJob(
        source="himalayas",
        title="AI Engineer",
        company="Acme",
        salary_min=22.8,
        salary_max="85,000.4",
    )
    assert job.salary_min == 23
    assert job.salary_max == 85000


def test_raw_job_invalid_or_non_positive_salary_becomes_none() -> None:
    job = RawJob(
        source="himalayas",
        title="AI Engineer",
        company="Acme",
        salary_min=0,
        salary_max="N/A",
    )
    assert job.salary_min is None
    assert job.salary_max is None


def test_himalayas_fetch_handles_float_salaries(monkeypatch) -> None:
    fake_resp = MagicMock()
    fake_resp.json.return_value = {
        "jobs": [
            {
                "guid": "job-1",
                "title": "Senior Python Engineer",
                "companyName": "CloudCorp",
                "locationRestrictions": ["Worldwide"],
                "applicationLink": "https://himalayas.app/jobs/job-1",
                "description": "<p>Build LLM agents</p>",
                "minSalary": 22.8,
                "maxSalary": 35.4,
                "currency": "USD",
                "pubDate": 1766000000,
            }
        ]
    }
    fake_resp.raise_for_status.return_value = None
    monkeypatch.setattr("jobradar.sources.himalayas.httpx.get", lambda *a, **kw: fake_resp)

    jobs = HimalayasSource().fetch()
    assert len(jobs) == 1
    assert jobs[0].salary_min == 23
    assert jobs[0].salary_max == 35
    assert jobs[0].salary_currency == "USD"


def test_clean_html_unescapes_greenhouse_html_and_preserves_structure() -> None:
    raw = (
        "&lt;div class=&quot;content-intro&quot;&gt;&lt;p&gt;Elastic builds Search AI.&lt;/p&gt;&lt;/div&gt;"
        "&lt;h2&gt;What You Will Be Doing&lt;/h2&gt;"
        "&lt;ul&gt;"
        "&lt;li&gt;&lt;strong&gt;UI.&lt;/strong&gt; Own Kibana views.&lt;/li&gt;"
        "&lt;li&gt;Agents&amp;nbsp;&amp;mdash;&amp;nbsp;multi-turn loops.&lt;/li&gt;"
        "&lt;/ul&gt;"
        "&lt;script&gt;alert('x')&lt;/script&gt;"
    )
    cleaned = clean_html(raw)
    assert "<" not in cleaned
    assert "&nbsp;" not in cleaned
    assert "&mdash;" not in cleaned
    assert "alert('x')" not in cleaned
    assert "Elastic builds Search AI." in cleaned
    assert "What You Will Be Doing" in cleaned
    assert "- UI. Own Kibana views." in cleaned
    assert "- Agents — multi-turn loops." in cleaned


def test_clean_html_preserves_plain_text_and_generics() -> None:
    raw = "About the role\n\nExperience with TypeScript Array<string> and Map<K, V>.\n- FastAPI\n- Python"
    cleaned = clean_html(raw)
    assert cleaned == raw


def test_greenhouse_fetch_cleans_escaped_html_content(monkeypatch) -> None:
    fake_resp = MagicMock()
    fake_resp.json.return_value = {
        "jobs": [
            {
                "id": 123,
                "title": "Senior Engineer",
                "location": {"name": "Remote - Spain"},
                "content": "&lt;div class=&quot;content-intro&quot;&gt;&lt;p&gt;Build AI&amp;nbsp;systems.&lt;/p&gt;&lt;/div&gt;",
                "absolute_url": "https://boards.greenhouse.io/elastic/jobs/123",
                "updated_at": "2026-12-01T10:00:00Z",
            }
        ]
    }
    fake_resp.raise_for_status.return_value = None
    monkeypatch.setattr("jobradar.sources.ats.httpx.get", lambda *a, **kw: fake_resp)

    jobs = ATSSource()._fetch_greenhouse("elastic", "Elastic")
    assert len(jobs) == 1
    assert jobs[0].description == "Build AI systems."


def test_ats_workable_and_personio_fetch(monkeypatch) -> None:
    workable_resp = MagicMock()
    workable_resp.json.return_value = {
        "jobs": [
            {
                "shortcode": "ABC123",
                "title": "Applied AI Engineer",
                "city": "Valencia",
                "country": "Spain",
                "telecommuting": True,
                "url": "https://apply.workable.com/demo/j/ABC123/",
                "description": "<p>Build LLM agents in Python.</p>",
                "published_on": "2026-12-10",
            }
        ]
    }
    workable_resp.raise_for_status.return_value = None
    monkeypatch.setattr("jobradar.sources.ats.httpx.get", lambda *a, **kw: workable_resp)

    w_jobs = ATSSource()._fetch_workable("demo", "DemoAI")
    assert len(w_jobs) == 1
    assert w_jobs[0].source == "workable:demo"
    assert w_jobs[0].remote_type == "remote"
    assert w_jobs[0].description == "Build LLM agents in Python."

    personio_resp = MagicMock()
    personio_resp.text = """<?xml version="1.0" encoding="UTF-8"?>
    <workzag-jobs>
      <position>
        <id>999</id>
        <name>AI Engineer (Remote EU)</name>
        <office>Remote - Europe</office>
        <createdAt>2026-12-12T10:00:00+00:00</createdAt>
        <jobDescriptions>
          <jobDescription>
            <name>Role</name>
            <value>&lt;p&gt;Build RAG and MCP tools.&lt;/p&gt;</value>
          </jobDescription>
        </jobDescriptions>
      </position>
    </workzag-jobs>"""
    personio_resp.raise_for_status.return_value = None
    monkeypatch.setattr("jobradar.sources.ats.httpx.get", lambda *a, **kw: personio_resp)

    p_jobs = ATSSource()._fetch_personio("euroai", "EuroAI")
    assert len(p_jobs) == 1
    assert p_jobs[0].source == "personio:euroai"
    assert p_jobs[0].remote_type == "remote"
    assert "Build RAG and MCP tools." in p_jobs[0].description


def test_working_nomads_and_hackernews_sources(monkeypatch) -> None:
    wn_resp = MagicMock()
    wn_resp.json.return_value = [
        {
            "url": "https://www.workingnomads.com/jobs/ai-eng-1",
            "title": "AI Agents Engineer",
            "company_name": "NomadAI",
            "category_name": "Development",
            "tags": "python,llm,ai",
            "location": "Europe",
            "description": "<p>Build agentic systems.</p>",
            "pub_date": "2026-12-15T12:00:00Z",
        },
        {
            "url": "https://www.workingnomads.com/jobs/sales-1",
            "title": "Sales Executive",
            "company_name": "OtherCo",
            "category_name": "Sales",
            "tags": "crm",
            "location": "USA",
            "description": "<p>Close deals.</p>",
            "pub_date": "2026-12-15T12:00:00Z",
        },
    ]
    wn_resp.raise_for_status.return_value = None
    monkeypatch.setattr("jobradar.sources.workingnomads.httpx.get", lambda *a, **kw: wn_resp)

    wn_jobs = WorkingNomadsSource().fetch()
    # Cualquier oficio: la categoría no filtra aquí, lo hace el prefiltro
    assert [job.title for job in wn_jobs] == ["AI Agents Engineer", "Sales Executive"]
    assert wn_jobs[0].remote_type == "remote"

    search_resp = MagicMock()
    search_resp.json.return_value = {"hits": [{"objectID": "42000001"}]}
    search_resp.raise_for_status.return_value = None

    item_resp = MagicMock()
    item_resp.json.return_value = {
        "children": [
            {
                "id": 42000099,
                "created_at": "2026-12-01T16:00:00Z",
                "text": "AgentCo | Forward Deployed AI Engineer | Remote (EU) | https://agentco.ai<p>Build Python LLM agents and MCP servers.</p>",
            }
        ]
    }
    item_resp.raise_for_status.return_value = None

    def _fake_hn_get(url, *args, **kwargs):
        return search_resp if "search_by_date" in url else item_resp

    monkeypatch.setattr("jobradar.sources.hackernews.httpx.get", _fake_hn_get)

    hn_jobs = HackerNewsHiringSource().fetch()
    assert len(hn_jobs) == 1
    assert hn_jobs[0].company == "AgentCo"
    assert hn_jobs[0].title == "Forward Deployed AI Engineer"
    assert hn_jobs[0].location == "Remote (EU)"
    assert hn_jobs[0].remote_type == "remote"


def test_jobicy_fetch_deduplicates_and_parses(monkeypatch) -> None:
    fake_resp = MagicMock()
    fake_resp.json.return_value = {
        "jobs": [
            {
                "id": 991,
                "jobTitle": "AI Agents Engineer",
                "companyName": "EuroAI",
                "jobGeo": "Europe",
                "url": "https://jobicy.com/jobs/991",
                "jobDescription": "<p>Python, FastAPI and <strong>LLM agents</strong>.</p>",
                "annualSalaryMin": 55000,
                "annualSalaryMax": 75000,
                "salaryCurrency": "EUR",
                "pubDate": "2026-12-10T10:00:00Z",
            }
        ]
    }
    fake_resp.raise_for_status.return_value = None
    monkeypatch.setattr("jobradar.sources.jobicy.httpx.get", lambda *a, **kw: fake_resp)

    src = JobicySource()
    src._limiter.min_interval_sec = 0
    jobs = src.fetch()
    assert len(jobs) == 1
    assert jobs[0].source == "jobicy"
    assert jobs[0].remote_type == "remote"
    assert jobs[0].salary_min == 55000
    assert "LLM agents" in jobs[0].description


def test_smartrecruiters_and_recruitee_ats_parsers(monkeypatch) -> None:
    sr_resp = MagicMock()
    sr_resp.json.return_value = {
        "content": [
            {
                "id": "sr-1",
                "name": "Applied AI Engineer",
                "location": {"city": "Valencia", "country": "es", "remote": True},
                "department": {"label": "AI"},
                "releasedDate": "2026-12-12T08:00:00Z",
            }
        ]
    }
    sr_resp.raise_for_status.return_value = None
    monkeypatch.setattr("jobradar.sources.ats.httpx.get", lambda *a, **kw: sr_resp)
    sr_jobs = ATSSource()._fetch_smartrecruiters("AcmeSR", "Acme SR")
    assert len(sr_jobs) == 1
    assert sr_jobs[0].source == "smartrecruiters:AcmeSR"
    assert sr_jobs[0].remote_type == "remote"

    rec_resp = MagicMock()
    rec_resp.json.return_value = {
        "offers": [
            {
                "id": 42,
                "title": "Python LLM Engineer",
                "locations": [{"name": "Barcelona, Spain"}],
                "remote": True,
                "description": "<p>Build RAG pipelines.</p>",
                "careers_url": "https://holded.recruitee.com/o/python-llm",
                "published_at": "2026-12-12T09:00:00Z",
            }
        ]
    }
    rec_resp.raise_for_status.return_value = None
    monkeypatch.setattr("jobradar.sources.ats.httpx.get", lambda *a, **kw: rec_resp)
    rec_jobs = ATSSource()._fetch_recruitee("holded", "Holded")
    assert len(rec_jobs) == 1
    assert rec_jobs[0].source == "recruitee:holded"
    assert rec_jobs[0].remote_type == "remote"
    assert rec_jobs[0].description == "Build RAG pipelines."


def test_jooble_infojobs_jsearch_skip_when_no_keys(monkeypatch) -> None:
    monkeypatch.setenv("JOOBLE_API_KEY", "")
    get_settings.cache_clear()
    monkeypatch.setenv("INFOJOBS_CLIENT_ID", "")
    get_settings.cache_clear()
    monkeypatch.setenv("INFOJOBS_CLIENT_SECRET", "")
    get_settings.cache_clear()
    monkeypatch.setenv("RAPIDAPI_KEY", "")
    get_settings.cache_clear()
    assert JoobleSource().fetch() == []
    assert InfoJobsSource().fetch() == []
    assert JSearchSource().fetch() == []


def test_jooble_infojobs_jsearch_parse_responses(monkeypatch) -> None:
    monkeypatch.setenv("JOOBLE_API_KEY", "test-jooble-key")
    get_settings.cache_clear()
    jooble_resp = MagicMock()
    jooble_resp.json.return_value = {
        "jobs": [
            {
                "id": "j-1",
                "title": "AI Engineer",
                "company": "Iberia AI",
                "location": "Valencia, Spain",
                "snippet": "<b>Python</b> & LLM agents",
                "link": "https://jooble.org/jdp/1",
                "updated": "2026-12-15T10:00:00Z",
            }
        ]
    }
    jooble_resp.raise_for_status.return_value = None
    monkeypatch.setattr("jobradar.sources.jooble.httpx.post", lambda *a, **kw: jooble_resp)
    jooble_src = JoobleSource()
    jooble_src._limiter.min_interval_sec = 0
    j_jobs = jooble_src.fetch()
    assert len(j_jobs) == 1
    assert j_jobs[0].source == "jooble"

    monkeypatch.setenv("INFOJOBS_CLIENT_ID", "cid")

    get_settings.cache_clear()
    monkeypatch.setenv("INFOJOBS_CLIENT_SECRET", "csec")
    get_settings.cache_clear()
    ij_resp = MagicMock()
    ij_resp.json.return_value = {
        "offers": [
            {
                "id": "ij-1",
                "title": "Ingeniero IA Python",
                "author": {"name": "Tech Valencia SL"},
                "city": "Valencia",
                "province": {"value": "Valencia"},
                "teleworking": {"key": "solo-teletrabajo"},
                "link": "https://www.infojobs.net/of-ij-1",
                "requirementMin": "Python, RAG, FastAPI",
                "salaryMin": {"value": 36000},
                "salaryMax": {"value": 45000},
                "published": "2026-12-16T09:00:00Z",
            }
        ]
    }
    ij_resp.raise_for_status.return_value = None
    monkeypatch.setattr("jobradar.sources.infojobs.httpx.get", lambda *a, **kw: ij_resp)
    ij_src = InfoJobsSource()
    ij_src._limiter.min_interval_sec = 0
    ij_jobs = ij_src.fetch()
    assert len(ij_jobs) == 1
    assert ij_jobs[0].remote_type == "remote"
    assert ij_jobs[0].salary_min == 36000

    monkeypatch.setenv("RAPIDAPI_KEY", "rapid-test-key")

    get_settings.cache_clear()
    js_resp = MagicMock()
    js_resp.json.return_value = {
        "data": {
            "jobs": [
                {
                    "job_id": "js-1",
                    "job_title": "Applied AI Engineer",
                    "employer_name": "Indeed Partner Corp",
                    "job_location": "Remote, Spain",
                    "job_is_remote": True,
                    "job_apply_link": "https://es.indeed.com/viewjob?jk=1",
                    "job_description": "Build MCP and Python AI agents.",
                    "job_min_salary": 45000,
                    "job_max_salary": 60000,
                    "job_salary_currency": "EUR",
                    "job_posted_at_datetime_utc": "2026-12-17T12:00:00Z",
                }
            ]
        }
    }
    js_resp.raise_for_status.return_value = None
    monkeypatch.setattr("jobradar.sources.jsearch.httpx.get", lambda *a, **kw: js_resp)
    js_src = JSearchSource()
    js_src._limiter.min_interval_sec = 0
    js_jobs = js_src.fetch()
    assert len(js_jobs) == 1
    assert js_jobs[0].source == "jsearch"
    assert js_jobs[0].remote_type == "remote"


def test_parse_salary_handles_european_and_us_formats() -> None:
    from jobradar.sources.base import parse_salary

    assert parse_salary("30.000") == 30000
    assert parse_salary("30.000 €") == 30000
    assert parse_salary("30.000,75 EUR") == 30001
    assert parse_salary("45,000.75 USD") == 45001
    assert parse_salary("45,5") == 46
    assert parse_salary("1.200.000") == 1200000
    assert parse_salary("25 000 - 30 000 €") == 25000
    assert parse_salary("25\u00a0000") == 25000
    assert parse_salary("25k") == parse_salary("25 K €") == 25000
    assert parse_salary("$45.5k") == 45500
    assert parse_salary("30 2024") == 30
    assert parse_salary("25 km") == 25
    assert parse_salary("0") is None
    assert parse_salary("sin especificar") is None


def test_infer_remote_type_respects_negations() -> None:
    from jobradar.sources.base import infer_remote_type

    assert infer_remote_type("AI Engineer Valencia", "No remote work possible, fully onsite") == "onsite"
    assert infer_remote_type("AI Engineer Madrid", "This is not a remote role. Hybrid 3 days.") == "hybrid"
    assert infer_remote_type("AI Engineer Valencia", "Sin teletrabajo, trabajo presencial.") == "onsite"


def test_robots_fail_closed_and_linkedin_denylist(monkeypatch) -> None:
    import httpx
    from jobradar.sources import base as base_mod
    from jobradar.sources.manual import build_manual_job

    base_mod._ROBOTS_CACHE.clear()
    # LinkedIn siempre bloqueado aunque robots no se consulte
    assert base_mod.is_allowed_by_robots("https://www.linkedin.com/jobs/view/123") is False

    # Error HTTP en robots.txt debe ser fail-closed
    def _boom(*_a, **_kw):
        raise httpx.ConnectError("network down")

    monkeypatch.setattr("jobradar.sources.base.httpx.get", _boom)
    assert base_mod.is_allowed_by_robots("https://fail-closed.example.com/jobs/1") is False

    # manual.py no intenta descargar LinkedIn ni loopback (SSRF)
    called = False

    def _should_not_fetch(*_a, **_kw):
        nonlocal called
        called = True
        raise AssertionError("No debía hacer GET")

    monkeypatch.setattr("jobradar.sources.manual.httpx.stream", _should_not_fetch)
    job_li = build_manual_job(title="AI Eng", company="Corp", url="https://www.linkedin.com/jobs/view/999")
    assert called is False
    assert "linkedin" in job_li.description.lower()

    job_ssrf = build_manual_job(title="AI Eng", company="Corp", url="http://127.0.0.1:8000/health")
    assert called is False
    assert "bloqueada" in job_ssrf.description.lower() or "no permitida" in job_ssrf.description.lower()


def test_manual_fetch_blocks_redirect_to_loopback_or_linkedin(monkeypatch) -> None:
    from types import SimpleNamespace
    from jobradar.sources.manual import build_manual_job

    monkeypatch.setattr("jobradar.sources.manual.is_allowed_by_robots", lambda _u: True)

    from contextlib import contextmanager

    @contextmanager
    def _redirect_to_local(_method, url, **_kw):
        if "public.example.com" in url:
            yield SimpleNamespace(status_code=302, headers={"location": "http://127.0.0.1:8000/health"})
            return
        raise AssertionError("No debía seguir redirección a 127.0.0.1")

    monkeypatch.setattr("jobradar.sources.manual.httpx.stream", _redirect_to_local)
    job = build_manual_job(title="AI Eng", company="Corp", url="https://public.example.com/go")
    assert "no permitida" in job.description.lower() or "bloqueada" in job.description.lower()


def test_rate_limiter_is_thread_safe() -> None:
    import time
    from concurrent.futures import ThreadPoolExecutor
    from jobradar.sources.base import RateLimiter

    limiter = RateLimiter(0.05)
    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _: limiter.wait(), range(4)))
    elapsed = time.monotonic() - t0
    # 4 llamadas con intervalo mínimo de 0.05s requieren al menos 3 intervalos (~0.15s)
    assert elapsed >= 0.13


def test_ats_fetch_runs_in_parallel_and_isolates_errors(tmp_path, monkeypatch) -> None:
    import threading
    import httpx
    import yaml

    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    (cfg_dir / "companies.yaml").write_text(
        yaml.safe_dump(
            {
                "companies": [
                    {"provider": "greenhouse", "slug": "c1", "company": "C1"},
                    {"provider": "lever", "slug": "c2", "company": "C2"},
                    {"provider": "ashby", "slug": "c3", "company": "C3"},
                    {"provider": "smartrecruiters", "slug": "c4", "company": "C4"},
                    {"provider": "recruitee", "slug": "c5", "company": "C5"},
                    {"provider": "workable", "slug": "boom", "company": "BoomCo"},
                ]
            }
        ),
        encoding="utf-8",
    )

    ats = ATSSource(config_dir=cfg_dir)

    all_fetching = threading.Barrier(6)  # solo se abre si las seis empresas coinciden

    def _waiting_job(provider_name: str):
        def _inner(slug: str, company: str, client=None):
            all_fetching.wait(timeout=10)
            if slug == "boom":
                raise httpx.ConnectError("down")
            return [
                RawJob(
                    source=f"{provider_name}:{slug}",
                    title=f"AI Engineer {company}",
                    company=company,
                    location="Remote",
                )
            ]

        return _inner

    monkeypatch.setattr(ats, "_fetch_greenhouse", _waiting_job("greenhouse"))
    monkeypatch.setattr(ats, "_fetch_lever", _waiting_job("lever"))
    monkeypatch.setattr(ats, "_fetch_ashby", _waiting_job("ashby"))
    monkeypatch.setattr(ats, "_fetch_smartrecruiters", _waiting_job("smartrecruiters"))
    monkeypatch.setattr(ats, "_fetch_recruitee", _waiting_job("recruitee"))
    monkeypatch.setattr(ats, "_fetch_workable", _waiting_job("workable"))

    jobs = ats.fetch()

    assert len(jobs) == 5
    assert len(ats.last_errors) == 1
    assert "workable:boom" in ats.last_errors[0]


def test_run_ingestion_fetches_sources_in_parallel_and_reports_progress(tmp_path) -> None:
    import threading
    from jobradar.db import get_engine, get_session_factory, init_db
    from jobradar.ingestion.pipeline import run_ingestion
    from jobradar.sources.base import JobSource

    all_fetching = threading.Barrier(6)  # solo se abre si las seis fuentes coinciden

    class _WaitingSource(JobSource):
        def __init__(self, name: str, should_fail: bool = False) -> None:
            self.name = name
            self.should_fail = should_fail

        def fetch(self) -> list[RawJob]:
            all_fetching.wait(timeout=10)
            if self.should_fail:
                raise RuntimeError("boom source")
            return [
                RawJob(
                    source=self.name,
                    title=f"AI Engineer {self.name}",
                    company=f"Co-{self.name}",
                    location="Remote EU",
                    description="Python LLM",
                )
            ]

    db_url = f"sqlite:///{tmp_path / 'parallel_ingest.db'}"
    init_db(db_url)
    factory = get_session_factory(db_url)

    sources = [_WaitingSource(f"s{i}", should_fail=(i == 5)) for i in range(6)]
    progress_events: list[tuple[int, int, str]] = []

    with factory() as db:
        runs = run_ingestion(
            db,
            sources=sources,
            on_progress=lambda done, total, name: progress_events.append((done, total, name)),
        )

    assert len(runs) == 6
    assert sum(1 for r in runs if r.status == "ok") == 5
    assert sum(1 for r in runs if r.status == "error") == 1
    assert sum(r.inserted_count for r in runs) == 5
    assert len(progress_events) == 6
    assert progress_events[-1][0] == 6
    assert progress_events[-1][1] == 6
    get_engine(db_url).dispose()


def test_manual_fetch_streams_and_stops_at_max_download_bytes(monkeypatch) -> None:
    from contextlib import contextmanager
    import jobradar.sources.manual as manual_mod

    monkeypatch.setattr(manual_mod, "is_allowed_by_robots", lambda _u: True)
    monkeypatch.setattr(manual_mod, "is_safe_external_url", lambda _u: True)

    chunks_read = 0

    class _HugeStreamResp:
        status_code = 200
        headers: dict[str, str] = {}

        def raise_for_status(self) -> None:
            return None

        def iter_bytes(self, chunk_size: int = 65536):
            nonlocal chunks_read
            for _ in range(100):  # 100 * 64KB = 6.4 MB (> 2 MB)
                chunks_read += 1
                yield b"a" * 65536

    @contextmanager
    def _fake_stream(*_a, **_kw):
        yield _HugeStreamResp()

    monkeypatch.setattr(manual_mod.httpx, "stream", _fake_stream)
    body, err = manual_mod._fetch_safe_html("https://jobs.example.com/huge")
    assert err is None
    assert body is not None
    assert len(body) <= manual_mod.MAX_DOWNLOAD_BYTES
    # Debe haberse detenido justo tras superar 2 MB (~33 chunks), no leer los 100 chunks
    assert chunks_read < 40


def test_personio_rejects_doctype_entity_and_oversized_xml(monkeypatch) -> None:
    import pytest

    ats = ATSSource()

    xxe_resp = MagicMock()
    xxe_resp.content = b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe "boom">]><workzag-jobs/>'
    xxe_resp.text = xxe_resp.content.decode("utf-8")
    xxe_resp.raise_for_status.return_value = None
    monkeypatch.setattr("jobradar.sources.ats.httpx.get", lambda *a, **kw: xxe_resp)

    with pytest.raises(ValueError, match="XML"):
        ats._fetch_personio("evilco", "EvilCo")

    huge_resp = MagicMock()
    huge_resp.content = b"x" * (6 * 1024 * 1024)
    huge_resp.text = huge_resp.content.decode("utf-8")
    huge_resp.raise_for_status.return_value = None
    monkeypatch.setattr("jobradar.sources.ats.httpx.get", lambda *a, **kw: huge_resp)

    with pytest.raises(ValueError, match="XML"):
        ats._fetch_personio("hugeco", "HugeCo")


def _rss(*items: tuple[str, str]) -> str:
    body = "".join(f"<item><title>{title}</title><link>{link}</link><guid>{link}</guid></item>" for title, link in items)
    return f'<rss version="2.0"><channel>{body}</channel></rss>'


def test_wwr_reads_both_feeds_and_survives_one_failure(monkeypatch) -> None:
    feeds = {
        WeWorkRemotelySource.RSS_URLS[0]: _rss(("A: Developer", "https://wwr.test/1")),
        WeWorkRemotelySource.RSS_URLS[1]: _rss(("A: Developer", "https://wwr.test/1"), ("B: Nurse", "https://wwr.test/2")),
    }

    def get(url, **kwargs):
        return httpx.Response(200 if url in feeds else 500, text=feeds.get(url, ""), request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", get)
    assert [job.title for job in WeWorkRemotelySource().fetch()] == ["Developer", "Nurse"]

    del feeds[WeWorkRemotelySource.RSS_URLS[1]]
    source = WeWorkRemotelySource()
    assert [job.title for job in source.fetch()] == ["Developer"] and source.last_errors

    feeds.clear()
    with pytest.raises(httpx.HTTPStatusError):
        WeWorkRemotelySource().fetch()


def test_adzuna_predicted_salary_is_not_stored(monkeypatch) -> None:
    monkeypatch.setenv("ADZUNA_APP_ID", "id")
    monkeypatch.setenv("ADZUNA_APP_KEY", "key")
    get_settings.cache_clear()
    base = {"company": {"display_name": "Acme"}, "salary_min": 20000.0, "salary_max": 25000.0}
    results = [
        {**base, "id": "1", "title": "Estimado", "salary_is_predicted": "1"},
        {**base, "id": "2", "title": "Publicado", "salary_is_predicted": "0"},
    ]
    monkeypatch.setattr(
        httpx, "get", lambda url, **kw: httpx.Response(200, json={"results": results}, request=httpx.Request("GET", url))
    )
    jobs = AdzunaSource().fetch()
    assert [(job.salary_min, job.salary_max) for job in jobs] == [(None, None), (20000, 25000)]
    assert [job.salary_predicted for job in jobs] == [True, False]


def _regional_prefs(text: str) -> None:
    (get_settings().profile_dir / "preferences.yaml").write_text(text, encoding="utf-8")


def _serve(monkeypatch, *, status: int = 200, **body) -> list[dict]:
    sent: list[dict] = []

    def get(url, **kwargs):
        sent.append(kwargs.get("params") or {})
        return httpx.Response(status, request=httpx.Request("GET", url), **body)

    monkeypatch.setattr(httpx, "get", get)
    return sent


_TODAY = datetime.now(UTC)
_OLD = _TODAY - timedelta(days=60)
_CASES = [("Administrativo", "León", _TODAY), ("Soldador", "León", _TODAY),
          ("Administrativo", "León", _OLD), ("Administrativo", "Burgos", _TODAY)]


def test_castilla_y_leon_keeps_only_matching_offers(monkeypatch) -> None:
    _regional_prefs('target_roles: [\'Administrativo "A"\', Administrativo]\nlocations: {allowed_cities: [León]}\n')
    records = [
        {"identificador": str(i), "titulo": title, "provincia": province, "localidad_asset0": "Ponferrada",
         "fecha_publicacion": day.strftime("%Y-%m-%d"), "descripcion": "<p>Tareas de oficina.</p>",
         "enlace_al_contenido": f"https://empleo.jcyl.es/{i}"}
        for i, (title, province, day) in enumerate(_CASES)
    ]
    sent = _serve(monkeypatch, json={"results": records})
    jobs = CastillaLeonSource().fetch()
    assert [(j.title, j.location, j.company, j.remote_type, j.dedup_key) for j in jobs] == [
        ("Administrativo", "Ponferrada, León, España", "No indicada", "onsite", "ecyl|0")
    ]
    assert jobs[0].description == "Tareas de oficina." and jobs[0].salary_min is None
    assert 'search(titulo,"Administrativo A")' in sent[0]["where"] and "fecha_publicacion>=" in sent[0]["where"]


def test_castilla_y_leon_matches_aliases_only_after_download(monkeypatch) -> None:
    _regional_prefs(
        "target_roles: [Administrativo]\nrole_aliases: [Auxiliar de oficina]\nlocations: {allowed_cities: [León]}\n"
    )
    sent = _serve(monkeypatch, json={"results": [{
        "identificador": "1", "titulo": "Auxiliar de oficina", "localidad_asset0": "León", "provincia": "León",
        "fecha_publicacion": _TODAY.strftime("%Y-%m-%d"), "descripcion": "Gestión de archivos.",
        "enlace_al_contenido": "https://empleo.jcyl.es/1",
    }]})

    jobs = CastillaLeonSource().fetch()

    assert [query["where"].split(" and ", 1)[0] for query in sent] == ['search(titulo,"Administrativo")']
    assert [job.title for job in jobs] == ["Auxiliar de oficina"]


def _ecyl_pages(monkeypatch, page) -> list[int]:
    _regional_prefs("target_roles: [Administrativo]\nlocations: {allowed_cities: [León]}\n")
    offsets: list[int] = []

    def get(url, params, **kwargs):
        offsets.append(params.get("offset", 0))
        status, results = page(offsets[-1])
        return httpx.Response(status, json={"results": results}, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", get)
    return offsets


def _ecyl_records(province: str, first: int, count: int) -> list[dict]:
    return [{"identificador": str(i), "titulo": "Administrativo", "provincia": province,
             "fecha_publicacion": _TODAY.strftime("%Y-%m-%d")} for i in range(first, first + count)]


def test_castilla_y_leon_finds_the_province_past_the_first_page(monkeypatch) -> None:
    offsets = _ecyl_pages(monkeypatch, lambda offset: (
        200, _ecyl_records("Burgos", 0, 100) if offset == 0 else _ecyl_records("León", 100, 1)))
    assert [job.external_id for job in CastillaLeonSource().fetch()] == ["100"]
    assert offsets == [0, 100]


def test_castilla_y_leon_keeps_earlier_pages_when_a_later_one_fails(monkeypatch) -> None:
    _ecyl_pages(monkeypatch, lambda offset: (500, []) if offset else (200, _ecyl_records("León", 0, 100)))
    source = CastillaLeonSource()
    assert len(source.fetch()) == 100 and source.last_errors


@pytest.mark.parametrize("bad", [None, "texto", {"a": 1}, [None], [*_ecyl_records("León", 500, 1), "roto"]])
def test_castilla_y_leon_keeps_earlier_pages_when_a_later_one_is_malformed(bad, monkeypatch) -> None:
    _ecyl_pages(monkeypatch, lambda offset: (200, bad if offset else _ecyl_records("León", 0, 100)))
    source = CastillaLeonSource()
    assert len(source.fetch()) == 100 and "TypeError" in source.last_errors[0]


@pytest.mark.parametrize("bad", [None, [None]])
def test_castilla_y_leon_fails_when_the_first_page_is_malformed(bad, monkeypatch) -> None:
    _ecyl_pages(monkeypatch, lambda offset: (200, bad))
    with pytest.raises(TypeError, match="Página de ECyL no válida"):
        CastillaLeonSource().fetch()


def test_castilla_y_leon_stops_paging_and_says_so(monkeypatch) -> None:
    offsets = _ecyl_pages(monkeypatch, lambda offset: (200, _ecyl_records("Burgos", 0, 100)))
    source = CastillaLeonSource()
    assert source.fetch() == [] and offsets == list(range(0, 1000, 100))
    assert "1000" in source.last_errors[0]


def test_feina_activa_keeps_only_published_matching_offers(monkeypatch) -> None:
    _regional_prefs("target_roles: [Administrativo]\nlocations: {allowed_cities: [Gerona]}\n")
    cases = [("Administrativo", "GIRONA", _TODAY, "PUBLISHED"), ("Soldador", "GIRONA", _TODAY, "PUBLISHED"),
             ("Administrativo", "GIRONA", _OLD, "PUBLISHED"), ("Administrativo", "BARCELONA", _TODAY, "PUBLISHED"),
             ("Administrativo", "GIRONA", _TODAY, "CLOSED")]
    ads = "".join(
        f"<ad><id>FA{i}</id><url>https://feina.test/{i}</url><title>{title}</title><content>Feines</content>"
        f"<company></company><date>{day:%d/%m/%Y}</date><city>PALAMÓS</city><region>{region}</region>"
        f"<status>{status}</status></ad>"
        for i, (title, region, day, status) in enumerate(cases)
    )
    _serve(monkeypatch, text=f"<ofertes><feinaactiva>{ads}</feinaactiva></ofertes>")
    jobs = CataluniaSource().fetch()
    assert [(j.location, j.company, j.dedup_key) for j in jobs] == [
        ("Palamós, Girona, España", "No indicada", "feinaactiva|FA0")
    ]


def test_feina_activa_matches_role_aliases(monkeypatch) -> None:
    _regional_prefs(
        "target_roles: [Administrativo]\nrole_aliases: [Auxiliar de oficina]\nlocations: {allowed_cities: [Girona]}\n"
    )
    _serve(
        monkeypatch,
        text=f"<ofertes><ad><id>FA1</id><title>Auxiliar de oficina</title><content>Gestión de archivos.</content>"
        f"<date>{_TODAY:%d/%m/%Y}</date><city>PALAMÓS</city><region>GIRONA</region>"
        "<status>PUBLISHED</status></ad></ofertes>",
    )

    assert [job.title for job in CataluniaSource().fetch()] == ["Auxiliar de oficina"]


def test_hackernews_matches_role_aliases(monkeypatch) -> None:
    _regional_prefs("target_roles: [Administrativo]\nrole_aliases: [Auxiliar de oficina]\n")
    responses = {
        HackerNewsHiringSource.SEARCH_URL: {"hits": [{"objectID": "42"}]},
        HackerNewsHiringSource.ITEM_URL.format(item_id="42"): {"children": [
            {"id": 43, "text": "Oficina | Auxiliar de oficina | Remote (EU)<p>Gestión de archivos.</p>"},
            {"id": 44, "text": "Taller | Soldador | Remote (EU)<p>Tareas de soldadura.</p>"},
        ]},
    }

    def get(url, **kwargs):
        return httpx.Response(200, json=responses[url], request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", get)

    assert [job.title for job in HackerNewsHiringSource().fetch()] == ["Auxiliar de oficina"]


@pytest.mark.parametrize("source", [CastillaLeonSource, CataluniaSource])
def test_regional_source_asks_nothing_outside_its_region(source, monkeypatch) -> None:
    _regional_prefs("target_roles: [Administrativo]\nlocations: {allowed_cities: [Madrid]}\n")
    sent = _serve(monkeypatch, text="")
    assert source().fetch() == [] and not sent


@pytest.mark.parametrize(
    "reply", [{"status": 302}, {"text": "<!DOCTYPE html><html></html>"}, {"text": "<html></html>"}]
)
@pytest.mark.parametrize("source", [CastillaLeonSource, CataluniaSource])
def test_blocked_regional_source_fails_alone(source, reply, monkeypatch, tmp_path) -> None:
    _regional_prefs("target_roles: [Administrativo]\nlocations: {allowed_cities: [León, Girona]}\n")
    _serve(monkeypatch, **reply)
    other = MagicMock(spec=["fetch", "name"])
    other.name, other.fetch.return_value = "otra", []
    db_url = f"sqlite:///{tmp_path / 'r.db'}"
    init_db(db_url)
    with get_session_factory(db_url)() as db:
        runs = run_ingestion(db, sources=[source(), other])
    assert {run.source_name: run.status for run in runs} == {source.name: "error", "otra": "ok"}
    get_engine(db_url).dispose()


def test_smartrecruiters_text_is_fetched_only_for_offers_worth_it(monkeypatch, tmp_path) -> None:
    _regional_prefs("target_roles: [Administrativo]\nlocations: {allowed_cities: [Madrid]}\n")
    asked: list[str] = []

    def get(url, **kwargs):
        asked.append(url.rsplit("/", 1)[1])
        sections = {"jobDescription": {"text": "<p>Gestionar facturas.</p>"}, "qualifications": {"text": "<p>Excel.</p>"}}
        status = 404 if url.endswith("/gone") else 200
        return httpx.Response(status, json={"jobAd": {"sections": sections}}, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", get)
    db_url = f"sqlite:///{tmp_path / 'e.db'}"
    init_db(db_url)
    cases = [("ok", "Administrativo", "pending_prefilter"), ("other", "Soldador", "pending_prefilter"),
             ("done", "Administrativo", "scored"), ("gone", "Administrativo", "pending_score")]
    with get_session_factory(db_url)() as db:
        for ext, title, status in cases:
            db.add(Job(source="smartrecruiters:Acme", external_id=ext, dedup_key=ext, title=title, company="Acme",
                       location="Madrid, ES", remote_type="onsite", description="Oficina", scoring_status=status,
                       posted_at=datetime.now(UTC)))
        db.commit()
        assert enrich_descriptions(db, load_preferences()) == 1
        texts = {job.external_id: job.description for job in db.query(Job)}
    assert sorted(asked) == ["gone", "ok"]
    assert "Gestionar facturas." in texts["ok"] and "Excel." in texts["ok"]
    assert texts["other"] == texts["done"] == texts["gone"] == "Oficina"
    get_engine(db_url).dispose()


def test_enrichment_failure_does_not_break_ingestion(monkeypatch, tmp_path) -> None:
    def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr("jobradar.ingestion.pipeline.enrich_descriptions", broken)
    source = MagicMock(spec=["fetch", "name"])
    source.name, source.fetch.return_value = "otra", []
    db_url = f"sqlite:///{tmp_path / 'f.db'}"
    init_db(db_url)
    with get_session_factory(db_url)() as db:
        assert [run.status for run in run_ingestion(db, sources=[source])] == ["ok"]
    get_engine(db_url).dispose()


def test_feina_activa_survives_a_doctype_inside_an_ad(monkeypatch) -> None:
    _regional_prefs("target_roles: [Administrativo]\nlocations: {allowed_cities: [Girona]}\n")
    ad = (f"<ad><id>1</id><url>https://feina.test/1</url><title>Administrativo</title>"
          f"<content><![CDATA[<!DOCTYPE html><p>Tasques</p>]]></content><date>{_TODAY:%d/%m/%Y}</date>"
          "<city>OLOT</city><region>GIRONA</region><status>PUBLISHED</status></ad>")
    _serve(monkeypatch, text=f"<ofertes><feinaactiva>{ad}</feinaactiva></ofertes>")
    assert [job.external_id for job in CataluniaSource().fetch()] == ["1"]
    _serve(monkeypatch, text="<!DOCTYPE ofertes [<!ENTITY a 'b'>]><ofertes></ofertes>")
    with pytest.raises(ValueError):
        CataluniaSource().fetch()
