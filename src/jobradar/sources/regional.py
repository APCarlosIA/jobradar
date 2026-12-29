"""Ofertas de los servicios públicos de empleo autonómicos, publicadas como datos abiertos."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta

import httpx

from jobradar.profile.preferences import Preferences, load_preferences, role_alternatives
from jobradar.profile.regions import city_aliases, plain_name, regions_for
from jobradar.scoring.prefilter import matches_target_role
from jobradar.sources.base import (
    JobSource,
    RawJob,
    USER_AGENT,
    clean_html,
    infer_remote_type,
    parse_datetime,
    sanitize_error_message,
)


class RegionalSource(JobSource):
    """Solo se consulta con un puesto y una provincia de la comunidad; guarda únicamente lo que casa."""

    region: str

    def __init__(self) -> None:
        self.last_errors: list[str] = []

    def records(self, roles: list[str], since: date) -> Iterator[dict[str, str]]:
        """Ofertas crudas con `id`, `title`, `posted`, `text`, `url`, `town`, `province` y `company`."""
        raise NotImplementedError

    def fetch(self) -> list[RawJob]:
        prefs: Preferences = load_preferences()
        query_roles = [text for role in prefs.target_roles for text in role_alternatives(role)]
        cities = prefs.locations.allowed_cities
        if not query_roles or self.region not in regions_for(cities):
            return []
        local_roles = prefs.all_target_roles()
        wanted = {plain_name(name) for city in cities for name in city_aliases(city)}
        since = (datetime.now(UTC) - timedelta(days=prefs.max_age_days or 30)).date()

        jobs: dict[str, RawJob] = {}
        for record in self.records(query_roles, since):
            title, town, province = record["title"].strip(), record["town"].strip(), record["province"].strip()
            posted = parse_datetime(record["posted"])
            if not title or not record["id"] or posted is None or posted.date() < since:
                continue
            if not matches_target_role(title, local_roles):
                continue
            if not wanted & {plain_name(town), plain_name(province)}:
                continue
            location = ", ".join(part for part in (town, province, "España") if part)
            description = clean_html(record["text"])
            mode = infer_remote_type(f"{title} {location}", description)
            jobs[record["id"]] = RawJob(
                source=self.name,
                external_id=record["id"],
                dedup_key=f"{self.name}|{record['id']}",
                title=title,
                company=record["company"].strip() or "No indicada",
                location=location,
                remote_type="onsite" if mode == "unknown" else mode,
                url=record["url"] or None,
                description=description,
                posted_at=posted,
            )
        return list(jobs.values())


class CastillaLeonSource(RegionalSource):
    """ECyL: API de datos abiertos de la Junta de Castilla y León (CC BY 4.0)."""

    name = "ecyl"
    region = "cyl"
    URL = "https://analisis.datosabiertos.jcyl.es/api/explore/v2.1/catalog/datasets/ofertas-de-empleo/records"
    PAGE = 100  # máximo por consulta de la API
    MAX_RECORDS = 1000

    def records(self, roles: list[str], since: date) -> Iterator[dict[str, str]]:
        self.last_errors = []
        answered, last_exc = False, None
        for role in roles[:5]:
            term = role.replace('"', "").replace("\\", "")
            params = {
                "where": f'search(titulo,"{term}") and fecha_publicacion>="{since.isoformat()}"',
                "order_by": "fecha_publicacion desc",
                "limit": self.PAGE,
            }
            # La provincia se filtra aquí: hay que pasar de la primera página, con tope
            for offset in range(0, self.MAX_RECORDS, self.PAGE):
                try:
                    response = httpx.get(
                        self.URL, params={**params, "offset": offset}, headers={"User-Agent": USER_AGENT}, timeout=30.0
                    )
                    response.raise_for_status()
                    results = response.json()["results"]
                    if not isinstance(results, list) or not all(isinstance(item, dict) for item in results):
                        raise TypeError("Página de ECyL no válida")
                except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                    last_exc = exc
                    self.last_errors.append(f"ecyl:{role} ({sanitize_error_message(exc)})")
                    break
                answered = True
                for item in results:
                    yield {
                        "id": str(item.get("identificador") or ""),
                        "title": str(item.get("titulo") or ""),
                        "posted": str(item.get("fecha_publicacion") or ""),
                        "text": str(item.get("descripcion") or ""),
                        "url": str(item.get("enlace_al_contenido") or ""),
                        "town": str(item.get("localidad_asset0") or ""),
                        "province": str(item.get("provincia") or ""),
                        "company": "",
                    }
                if len(results) < self.PAGE:
                    break
            else:
                self.last_errors.append(f"ecyl:{role} (solo se han mirado las {self.MAX_RECORDS} más recientes)")
        if not answered and last_exc:
            raise last_exc


class CataluniaSource(RegionalSource):
    """Feina Activa: listado completo en XML; se filtra y el resto se descarta."""

    name = "feinaactiva"
    region = "cataluna"
    URL = "https://feinaactiva.gencat.cat/api/offers/offers-xml"

    def records(self, roles: list[str], since: date) -> Iterator[dict[str, str]]:
        response = httpx.get(self.URL, headers={"User-Agent": USER_AGENT}, timeout=60.0)
        response.raise_for_status()
        text = response.text
        # Sin DOCTYPE no hay entidades que puedan expandirse sin límite
        if "<!DOCTYPE" in text.partition("<ofertes")[0]:
            raise ValueError("Feina Activa no ha devuelto su listado de ofertas")
        root = ET.fromstring(text)
        if root.tag != "ofertes":
            raise ValueError("Feina Activa no ha devuelto su listado de ofertas")
        for ad in root.iter("ad"):
            field = {child.tag: child.text or "" for child in ad}
            if field.get("status") != "PUBLISHED":
                continue
            day, _, rest = field.get("date", "").partition("/")
            month, _, year = rest.partition("/")
            yield {
                "id": field.get("id", ""),
                "title": field.get("title", ""),
                "posted": f"{year}-{month}-{day}",
                "text": field.get("content", ""),
                "url": field.get("url", ""),
                "town": field.get("city", "").title(),
                "province": field.get("region", "").title(),
                "company": field.get("company", ""),
            }
