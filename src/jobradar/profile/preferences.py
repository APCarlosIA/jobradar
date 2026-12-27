"""Carga y validación de `profile/preferences.yaml`."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, model_validator

from jobradar.config import get_settings

# «Ingeniero/a», «Enfermeros/as», «Programador(a)», «Diseñador/ora»
GENDER_MARK_RE = re.compile(r"(?<=[^\W\d_]{3})[/(]-?(?:o/a|a/o|as?|os?|es|ora)\b\)?", re.IGNORECASE)


class SalaryConfig(BaseModel):
    current_gross_eur: int = 20000
    min_target_gross_eur: int = 30000
    three_year_goal_eur: int = 55000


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
    allowed_cities: list[str] = Field(default_factory=lambda: ["Valencia"])
    allow_remote_spain: bool = True
    allow_remote_eu: bool = True
    remote_min_preference: str = "hybrid"


class RubricConfig(BaseModel):
    """Rúbrica personalizable para calibrar las 5 subpuntuaciones del LLM."""

    market_region: str = "Europa / UE"
    target_seniority_range: str = "acorde al seniority real del candidato y sus proyectos"
    seniority_dealbreaker: str = "brecha de seniority insalvable (ej. 5+ años por encima, Staff o Director)"
    technical_focus_high: str = "ingeniería real con el stack objetivo del candidato"
    technical_focus_mid: str = "rol híbrido con parte de ingeniería y parte de integración/orquestación"
    technical_focus_low: str = "mantenimiento repetitivo o rol ajeno al stack objetivo"
    company_growth_high: str = "empresa de producto tecnológico propio o startup con ingeniería fuerte"
    company_growth_mid: str = "consultoría técnica especializada con código real o cliente final tecnológico"
    company_growth_low: str = "consultoría body-shop de alta rotación o proyecto sin recorrido técnico"


class TechnologiesConfig(BaseModel):
    want_more: list[str] = Field(default_factory=list)
    want_less: list[str] = Field(default_factory=list)


class AnonymizeConfig(BaseModel):
    enabled: bool = True
    candidate_name: str = ""
    keep_city: str = "Valencia, España"
    keep_current_role: str = "AI Engineer junior en Empresa Actual"


class Preferences(BaseModel):
    seniority: str = "Junior (~1 año de experiencia, Graduado en Ingeniería Informática)"
    target_roles: list[str] = Field(default_factory=lambda: ["AI Engineer", "Applied AI Engineer"])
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
