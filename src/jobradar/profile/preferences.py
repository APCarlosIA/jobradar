"""Carga y validación de `profile/preferences.yaml`."""

from __future__ import annotations

import re
from itertools import zip_longest
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

from jobradar.config import get_settings

# «Ingeniero/a», «Enfermeros/as», «Programador(a)», «Diseñador/ora»
GENDER_MARK_RE = re.compile(r"(?<=[^\W\d_]{3})[/(]-?(?:o/a|a/o|as?|os?|es|ora)\b\)?", re.IGNORECASE)


class SalaryConfig(BaseModel):
    """Sueldos brutos anuales; 0 significa «no indicado»."""

    current_gross_eur: int = 0
    min_target_gross_eur: int = 0
    three_year_goal_eur: int = 0


class WeightsConfig(BaseModel):
    encaje_tecnico: int = 20
    codigo_agentes: int = 25
    salario_vs_actual: int = 25
    remoto_flexibilidad: int = 15
    crecimiento_producto: int = 15

    @model_validator(mode="after")
    def validate_sum_100(self) -> WeightsConfig:
        total = (
            self.encaje_tecnico
            + self.codigo_agentes
            + self.salario_vs_actual
            + self.remoto_flexibilidad
            + self.crecimiento_producto
        )
        if total != 100:
            raise ValueError(f"Los pesos de puntuación deben sumar 100 (actual: {total})")
        return self


class LocationsConfig(BaseModel):
    country: str = "España"
    allowed_cities: list[str] = Field(default_factory=list)
    allow_remote_spain: bool = True
    allow_remote_eu: bool = True
    remote_min_preference: str = "hybrid"


class RubricConfig(BaseModel):
    """Rúbrica personalizable para calibrar las 5 subpuntuaciones del LLM."""

    market_region: str = "Europa / UE"
    target_seniority_range: str = "acorde a la experiencia real del candidato"
    seniority_dealbreaker: str = "brecha de experiencia insalvable (ej. 5+ años por encima o un puesto directivo)"
    technical_focus_high: str = "casi todo el trabajo es el que el candidato quiere hacer"
    technical_focus_mid: str = "parte del trabajo es el que busca y parte no"
    technical_focus_low: str = "tareas repetitivas o ajenas a lo que busca"
    company_growth_high: str = "empresa sólida, con formación y recorrido profesional claro"
    company_growth_mid: str = "empresa estable con recorrido limitado o poco definido"
    company_growth_low: str = "alta rotación o puesto sin recorrido"


class TechnologiesConfig(BaseModel):
    want_more: list[str] = Field(default_factory=list)
    want_less: list[str] = Field(default_factory=list)


class AnonymizeConfig(BaseModel):
    enabled: bool = True
    candidate_name: str = ""
    keep_city: str = ""
    keep_current_role: str = ""

    @field_validator("candidate_name")
    @classmethod
    def drop_template_name(cls, name: str) -> str:
        return "" if name.strip() == "Tu Nombre Completo" else name  # texto de plantillas antiguas


class Preferences(BaseModel):
    seniority: str = "Según la experiencia del CV"
    target_roles: list[str] = Field(default_factory=list)
    role_aliases: list[str] = Field(default_factory=list)
    locations: LocationsConfig = Field(default_factory=LocationsConfig)
    salary: SalaryConfig = Field(default_factory=SalaryConfig)
    weights: WeightsConfig = Field(default_factory=WeightsConfig)
    technologies: TechnologiesConfig = Field(default_factory=TechnologiesConfig)
    favorite_companies: list[str] = Field(default_factory=list)
    blacklist_companies: list[str] = Field(default_factory=list)
    dealbreakers: list[str] = Field(default_factory=list)
    max_age_days: int | None = 30
    ats_max_age_days: int | None = 90
    anonymize: AnonymizeConfig = Field(default_factory=AnonymizeConfig)
    rubric: RubricConfig = Field(default_factory=RubricConfig)

    @field_validator("target_roles", "role_aliases")
    @classmethod
    def drop_roles_without_text(cls, roles: list[str]) -> list[str]:
        return [role for role in roles if any(ch.isalnum() for ch in role)]

    def all_target_roles(self) -> list[str]:
        """Puestos y variantes para el filtrado local, en orden de preferencia."""
        unique: dict[str, str] = {}
        for role in (*self.target_roles, *self.role_aliases):
            unique.setdefault(role.strip().casefold(), role)
        return list(unique.values())


def role_alternatives(role: str) -> list[str]:
    """Separa por barras: «Frontend/Backend Developer» son «Frontend Developer» y «Backend Developer»."""
    found: list[str] = []
    for part in re.split(r"\s+/\s+", GENDER_MARK_RE.sub("", role)):
        sides = part.split("/")
        joined = re.search(r"\S+/\S+", part)
        if joined and any(len(side.split()) < 2 for side in sides):
            sides = [part.replace(joined[0], word) for word in joined[0].split("/")]
        found += [side.replace("/", " ").strip() for side in sides]
    return [text for text in found if any(ch.isalnum() for ch in text)]


def search_terms(prefs: Preferences, limit: int = 5) -> list[str]:
    """Términos de búsqueda: primero los puestos y después `want_more`, sin duplicados. Sin puestos no se busca."""
    roles = [text for role in prefs.target_roles for text in role_alternatives(role)]
    if not roles:
        return []
    unique: dict[str, str] = {}
    for term in (*roles, *prefs.technologies.want_more):
        unique.setdefault(term.strip().casefold(), term.strip())
    unique.pop("", None)
    return list(unique.values())[:limit]


def search_queries(prefs: Preferences, limit: int) -> list[tuple[str, str]]:
    """Pares `(término, ciudad)`; ciudad vacía = todo el país. Alterna para que `limit` no deje fuera las ciudades."""
    terms = search_terms(prefs, limit)
    if not terms:
        return []
    in_cities = [(terms[0], city) for city in prefs.locations.allowed_cities[:2]]
    nationwide = [(term, "") for term in terms[1:]]
    mixed = [query for pair in zip_longest(in_cities, nationwide) for query in pair if query]
    return [(terms[0], ""), *mixed][:limit]


def load_preferences(profile_dir: Path | None = None) -> Preferences:
    """Carga `profile/preferences.yaml` o la plantilla de ejemplo si no existe."""
    settings = get_settings()
    pdir = profile_dir or settings.profile_dir
    pref_path = pdir / "preferences.yaml"
    if not pref_path.exists():
        pref_path = settings.config_dir / "preferences.example.yaml"
    if not pref_path.exists():
        return Preferences()

    data: dict[str, Any] = yaml.safe_load(pref_path.read_text(encoding="utf-8")) or {}
    return Preferences.model_validate(data)


def has_configured_profile(profile_dir: Path | None = None) -> bool:
    """Devuelve True si el usuario ya configuró `preferences.yaml` o algún CV en `profile/`."""
    pdir = profile_dir or get_settings().profile_dir
    return any(
        (pdir / fname).exists()
        for fname in ("preferences.yaml", "cv.pdf", "cv.md")
    )


def save_preferences(prefs: Preferences, profile_dir: Path | None = None) -> Path:
    """Valida y guarda `profile/preferences.yaml` de forma atómica."""
    pdir = profile_dir or get_settings().profile_dir
    pdir.mkdir(parents=True, exist_ok=True)
    validated = Preferences.model_validate(prefs.model_dump())
    target = pdir / "preferences.yaml"
    tmp_path = pdir / "preferences.yaml.tmp"
    content = yaml.safe_dump(
        validated.model_dump(),
        allow_unicode=True,
        sort_keys=False,
    )
    tmp_path.write_text(content, encoding="utf-8")
    tmp_path.replace(target)
    return target
