"""Fuente abierta: Hacker News 'Ask HN: Who is hiring?' vía API pública de Algolia."""

from __future__ import annotations

import re

import httpx

from jobradar.profile.preferences import load_preferences
from jobradar.scoring.prefilter import matches_target_role, targets_ai
from jobradar.sources.base import (
    JobSource,
    RawJob,
    USER_AGENT,
    clean_html,
    infer_remote_type,
    parse_datetime,
)

_URL_RE = re.compile(r"https?://[^\s<>)\"']+", re.IGNORECASE)
_AI_OR_TECH_HINT_RE = re.compile(
    r"\b(?:ai|llm|llms|agent|agents|agentic|rag|mcp|model context protocol|"
    r"machine learning|ml|nlp|forward deployed|applied ai|genai|generative ai|"
    r"inference|vllm|azure|copilot studio|power platform|n8n|low[\s-]?code|no[\s-]?code)\b",
    re.IGNORECASE,
)
_NON_HIRING_PREFIX_RE = re.compile(
    r"^(?:seeking work|closed:|hi\s+\w+,?|hello\s+\w+,?)",
    re.IGNORECASE,
)
_LOC_HINT_RE = re.compile(
    r"\b(?:remote|onsite|on-site|hybrid|eu|europe|emea|spain|españa|valencia|global|worldwide|anywhere|"
    r"london|berlin|paris|amsterdam|madrid|barcelona|sf|san francisco|nyc|new york|us|usa|uk|canada|germany)\b",
    re.IGNORECASE,
)


def _parse_hn_header(first_line: str, default_title: str) -> tuple[str, str, str]:
    """Extrae (company, title, location) de la primera línea tipo `Company | Role | Location | ...`."""
    parts = [p.strip() for p in first_line.split("|") if p.strip()]
    if not parts:
        return "HN Startup", default_title, "Desconocida"

    company = parts[0][:120]
    title = ""
    location = ""

    for segment in parts[1:]:
        if _URL_RE.match(segment):
            continue
        if not location and _LOC_HINT_RE.search(segment):
            location = segment[:160]
        elif not title:
            title = segment[:180]
        elif not location:
            location = segment[:160]

    if not title:
        title = default_title
    if not location:
        location = "Remote" if "remote" in first_line.lower() else "Desconocida"
    return company, title, location


class HackerNewsHiringSource(JobSource):
    """Extrae ofertas del hilo mensual más reciente 'Ask HN: Who is hiring?' (sin API key)."""

    name = "hn_hiring"
    SEARCH_URL = "https://hn.algolia.com/api/v1/search_by_date"
    ITEM_URL = "https://hn.algolia.com/api/v1/items/{item_id}"

    def fetch(self) -> list[RawJob]:
        search_resp = httpx.get(
            self.SEARCH_URL,
            params={
                "query": "Ask HN: Who is hiring?",
                "tags": "story,author_whoishiring",
                "hitsPerPage": 2,
            },
            headers={"User-Agent": USER_AGENT},
            timeout=15.0,
        )
        search_resp.raise_for_status()
        hits = search_resp.json().get("hits", [])
        if not hits:
            return []

        thread_id = str(hits[0].get("objectID") or "").strip()
        if not thread_id:
            return []

        item_resp = httpx.get(
            self.ITEM_URL.format(item_id=thread_id),
            headers={"User-Agent": USER_AGENT},
            timeout=25.0,
        )
        item_resp.raise_for_status()
        children = item_resp.json().get("children", [])
        if not isinstance(children, list):
            return []

        roles = load_preferences().all_target_roles()
        ai_rules = targets_ai(roles)
        default_title = "AI / Software Engineer" if ai_rules else "Puesto sin indicar"
        jobs: list[RawJob] = []
        for child in children:
            if not isinstance(child, dict):
                continue
            raw_text = str(child.get("text") or "").strip()
            if not raw_text:
                continue
            desc = clean_html(raw_text)
            if not desc:
                continue

            lines = [ln.strip() for ln in desc.splitlines() if ln.strip()]
            if not lines:
                continue
            first_line = lines[0]
            if _NON_HIRING_PREFIX_RE.search(first_line) or "|" not in first_line:
                continue
            company, title, loc = _parse_hn_header(first_line, default_title)
            # Antes del tope de 150: si no, ofertas ajenas dejarían fuera las que interesan
            is_ai_offer = ai_rules and _AI_OR_TECH_HINT_RE.search(desc)
            if roles and not is_ai_offer and not matches_target_role(title, roles):
                continue
            child_id = str(child.get("id") or "").strip()
            hn_url = f"https://news.ycombinator.com/item?id={child_id}" if child_id else None

            jobs.append(
                RawJob(
                    source=self.name,
                    external_id=child_id or None,
                    title=title,
                    company=company,
                    location=loc,
                    remote_type=infer_remote_type(f"{first_line} {loc}", desc),
                    url=hn_url,
                    description=desc,
                    posted_at=parse_datetime(child.get("created_at") or child.get("created_at_i")),
                )
            )
            if len(jobs) >= 150:
                break

        return jobs
