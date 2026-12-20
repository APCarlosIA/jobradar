"""Portales de carreras públicos: Greenhouse, Lever, Ashby, SmartRecruiters, Recruitee, Workable y Personio."""

from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from pathlib import Path

import httpx
import yaml

from jobradar.config import get_settings
from jobradar.sources.base import (
    JobSource,
    RateLimiter,
    RawJob,
    USER_AGENT,
    clean_html,
    infer_remote_type,
    parse_datetime,
)

logger = logging.getLogger(__name__)


def load_companies_config(config_dir: Path | None = None) -> list[dict[str, str]]:
    """Carga la lista de empresas desde `config/companies.yaml`."""
    cdir = config_dir or get_settings().config_dir
    path = cdir / "companies.yaml"
    if not path.exists():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return list(data.get("companies", []))


class ATSSource(JobSource):
    """Consulta endpoints públicos de Greenhouse, Lever, Ashby, SmartRecruiters, Recruitee, Workable y Personio."""

    name = "ats"

    def __init__(self, config_dir: Path | None = None) -> None:
        self.config_dir = config_dir
        self._limiter = RateLimiter(0.25)
        self.last_errors: list[str] = []

    def fetch(self) -> list[RawJob]:
        companies = load_companies_config(self.config_dir)
        jobs: list[RawJob] = []
        self.last_errors = []
        for entry in companies:
            provider = (entry.get("provider") or "").lower()
            slug = (entry.get("slug") or "").strip()
            company = (entry.get("company") or slug).strip()
            if not slug:
                continue
            self._limiter.wait()
            try:
                if provider == "greenhouse":
                    jobs.extend(self._fetch_greenhouse(slug, company))
                elif provider == "lever":
                    jobs.extend(self._fetch_lever(slug, company))
                elif provider == "ashby":
                    jobs.extend(self._fetch_ashby(slug, company))
                elif provider == "smartrecruiters":
                    jobs.extend(self._fetch_smartrecruiters(slug, company))
                elif provider == "recruitee":
                    jobs.extend(self._fetch_recruitee(slug, company))
                elif provider == "workable":
                    jobs.extend(self._fetch_workable(slug, company))
                elif provider == "personio":
                    jobs.extend(self._fetch_personio(slug, company))
            except (httpx.HTTPError, ET.ParseError, ValueError) as exc:
                err_note = f"{provider}:{slug} ({type(exc).__name__})"
                self.last_errors.append(err_note)
                logger.warning("Error consultando ATS %s: %s", err_note, exc)
                continue
        return jobs

    def _fetch_greenhouse(self, slug: str, company: str) -> list[RawJob]:
        url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"
        resp = httpx.get(url, headers={"User-Agent": USER_AGENT}, timeout=15.0)
        resp.raise_for_status()
        items = resp.json().get("jobs", [])
        out: list[RawJob] = []
        for item in items:
            title = str(item.get("title") or "").strip()
            loc = str((item.get("location") or {}).get("name") or "Desconocida")
            desc = clean_html(str(item.get("content") or ""))
            if not title:
                continue
            out.append(
                RawJob(
                    source=f"greenhouse:{slug}",
                    external_id=str(item.get("id") or ""),
                    title=title,
                    company=company,
                    location=loc,
                    remote_type=infer_remote_type(f"{title} {loc}", desc),
                    url=item.get("absolute_url"),
                    description=desc,
                    posted_at=parse_datetime(item.get("updated_at") or item.get("first_published")),
                )
            )
        return out

    def _fetch_lever(self, slug: str, company: str) -> list[RawJob]:
        url = f"https://api.lever.co/v0/postings/{slug}?mode=json"
        resp = httpx.get(url, headers={"User-Agent": USER_AGENT}, timeout=15.0)
        resp.raise_for_status()
        items = resp.json()
        if not isinstance(items, list):
            return []
        out: list[RawJob] = []
        for item in items:
            title = str(item.get("text") or "").strip()
            cats = item.get("categories") or {}
            loc = str(cats.get("location") or "Desconocida")
            desc = clean_html(str(item.get("descriptionPlain") or item.get("description") or ""))
            if not title:
                continue
            out.append(
                RawJob(
                    source=f"lever:{slug}",
                    external_id=str(item.get("id") or ""),
                    title=title,
                    company=company,
                    location=loc,
                    remote_type=infer_remote_type(f"{title} {loc} {item.get('workplaceType', '')}"),
                    url=item.get("hostedUrl"),
                    description=desc,
                    posted_at=parse_datetime(item.get("createdAt")),
                )
            )
        return out

    def _fetch_ashby(self, slug: str, company: str) -> list[RawJob]:
        url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}"
        resp = httpx.get(url, headers={"User-Agent": USER_AGENT}, timeout=15.0)
        resp.raise_for_status()
        items = resp.json().get("jobs", [])
        out: list[RawJob] = []
        for item in items:
            title = str(item.get("title") or "").strip()
            loc_parts = [str(item.get("location") or "").strip()]
            for sec in item.get("secondaryLocations") or []:
                sec_name = str((sec or {}).get("location") or "").strip()
                if sec_name and sec_name not in loc_parts:
                    loc_parts.append(sec_name)
            loc = "; ".join(p for p in loc_parts if p) or "Desconocida"
            desc = clean_html(str(item.get("descriptionPlain") or item.get("descriptionHtml") or ""))
            if not title:
                continue
            workplace_type = str(item.get("workplaceType") or "")
            out.append(
                RawJob(
                    source=f"ashby:{slug}",
                    external_id=str(item.get("id") or ""),
                    title=title,
                    company=company,
                    location=loc,
                    remote_type=(
                        "remote"
                        if item.get("isRemote") or workplace_type.lower() == "remote"
                        else infer_remote_type(f"{title} {loc} {workplace_type}")
                    ),
                    url=item.get("jobUrl"),
                    description=desc,
                    posted_at=parse_datetime(item.get("updatedAt") or item.get("publishedAt")),
                )
            )
        return out

    def _fetch_smartrecruiters(self, slug: str, company: str) -> list[RawJob]:
        url = f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100"
        resp = httpx.get(url, headers={"User-Agent": USER_AGENT}, timeout=15.0)
        resp.raise_for_status()
        items = resp.json().get("content", [])
        out: list[RawJob] = []
        for item in items:
            title = str(item.get("name") or "").strip()
            if not title:
                continue
            loc_obj = item.get("location") or {}
            loc_parts = [
                str(loc_obj.get("city") or "").strip(),
                str(loc_obj.get("region") or "").strip(),
                str(loc_obj.get("country") or "").strip().upper(),
            ]
            loc = ", ".join(p for p in loc_parts if p) or "Desconocida"
            is_remote = bool(loc_obj.get("remote"))
            if is_remote and "remote" not in loc.lower():
                loc = f"{loc} (Remote)" if loc != "Desconocida" else "Remote"
            posting_id = str(item.get("id") or "").strip()
            dept = str((item.get("department") or {}).get("label") or "").strip()
            func_label = str((item.get("function") or {}).get("label") or "").strip()
            exp_label = str((item.get("experienceLevel") or {}).get("label") or "").strip()
            desc_parts = [p for p in (dept, func_label, exp_label) if p]
            desc = " | ".join(desc_parts)
            out.append(
                RawJob(
                    source=f"smartrecruiters:{slug}",
                    external_id=posting_id,
                    title=title,
                    company=company,
                    location=loc,
                    remote_type="remote" if is_remote else infer_remote_type(f"{title} {loc}"),
                    url=f"https://jobs.smartrecruiters.com/{slug}/{posting_id}" if posting_id else None,
                    description=desc,
                    posted_at=parse_datetime(item.get("releasedDate")),
                )
            )
        return out

    def _fetch_recruitee(self, slug: str, company: str) -> list[RawJob]:
        url = f"https://{slug}.recruitee.com/api/offers/"
        resp = httpx.get(url, headers={"User-Agent": USER_AGENT}, timeout=15.0)
        resp.raise_for_status()
        items = resp.json().get("offers", [])
        out: list[RawJob] = []
        for item in items:
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            loc_parts: list[str] = []
            for loc_entry in item.get("locations") or []:
                name = str((loc_entry or {}).get("name") or "").strip()
                if not name:
                    city = str((loc_entry or {}).get("city") or "").strip()
                    country = str((loc_entry or {}).get("country") or "").strip()
                    name = ", ".join(p for p in (city, country) if p)
                if name and name not in loc_parts:
                    loc_parts.append(name)
            loc = "; ".join(loc_parts) or str(item.get("location") or "Desconocida")
            is_remote = bool(item.get("remote"))
            if is_remote and "remote" not in loc.lower():
                loc = f"{loc} (Remote)" if loc != "Desconocida" else "Remote"
            raw_desc = "\n\n".join(
                p for p in (str(item.get("description") or ""), str(item.get("requirements") or "")) if p
            )
            desc = clean_html(raw_desc)
            out.append(
                RawJob(
                    source=f"recruitee:{slug}",
                    external_id=str(item.get("id") or ""),
                    title=title,
                    company=company,
                    location=loc,
                    remote_type="remote" if is_remote else infer_remote_type(f"{title} {loc}", desc),
                    url=item.get("careers_url") or item.get("careers_apply_url"),
                    description=desc,
                    posted_at=parse_datetime(item.get("published_at") or item.get("created_at")),
                )
            )
        return out

    def _fetch_workable(self, slug: str, company: str) -> list[RawJob]:
        url = f"https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true"
        resp = httpx.get(url, headers={"User-Agent": USER_AGENT}, timeout=15.0)
        resp.raise_for_status()
        items = resp.json().get("jobs", [])
        out: list[RawJob] = []
        for item in items:
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            loc_parts = [
                str(item.get("city") or "").strip(),
                str(item.get("state") or "").strip(),
                str(item.get("country") or "").strip(),
            ]
            loc = ", ".join(p for p in loc_parts if p) or "Desconocida"
            desc = clean_html(str(item.get("description") or ""))
            remote_type = "remote" if item.get("telecommuting") else infer_remote_type(f"{title} {loc}", desc)
            out.append(
                RawJob(
                    source=f"workable:{slug}",
                    external_id=str(item.get("shortcode") or ""),
                    title=title,
                    company=company,
                    location=loc,
                    remote_type=remote_type,
                    url=item.get("url") or item.get("application_url"),
                    description=desc,
                    posted_at=parse_datetime(item.get("published_on") or item.get("created_at")),
                )
            )
        return out

    def _fetch_personio(self, slug: str, company: str) -> list[RawJob]:
        url = f"https://{slug}.jobs.personio.de/xml"
        resp = httpx.get(url, headers={"User-Agent": USER_AGENT}, timeout=15.0)
        resp.raise_for_status()
        root = ET.fromstring(resp.text)
        out: list[RawJob] = []
        for pos in root.findall(".//position"):
            title = (pos.findtext("name") or "").strip()
            if not title:
                continue
            ext_id = (pos.findtext("id") or "").strip()
            office = (pos.findtext("office") or "").strip()
            additional = [
                el.text.strip()
                for el in pos.findall(".//additionalOffices/office")
                if el.text and el.text.strip()
            ]
            loc_parts = [p for p in [office, *additional] if p]
            loc = "; ".join(dict.fromkeys(loc_parts)) or "Desconocida"
            desc_blocks: list[str] = []
            for jd in pos.findall(".//jobDescriptions/jobDescription"):
                heading = (jd.findtext("name") or "").strip()
                val = clean_html(jd.findtext("value") or "")
                if heading and val:
                    desc_blocks.append(f"{heading}\n{val}")
                elif val:
                    desc_blocks.append(val)
            desc = "\n\n".join(desc_blocks)
            out.append(
                RawJob(
                    source=f"personio:{slug}",
                    external_id=ext_id,
                    title=title,
                    company=company,
                    location=loc,
                    remote_type=infer_remote_type(f"{title} {loc}", desc),
                    url=f"https://{slug}.jobs.personio.de/job/{ext_id}" if ext_id else None,
                    description=desc,
                    posted_at=parse_datetime(pos.findtext("createdAt")),
                )
            )
        return out
