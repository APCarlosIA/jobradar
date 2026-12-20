"""Carga y validación de `profile/preferences.yaml`."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, model_validator

from jobradar.config import get_settings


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
    allowed_cities: list[str] = Field(default_factory=lambda: ["Valencia"])
    allow_remote_spain: bool = True
    allow_remote_eu: bool = True
    remote_min_preference: str = "hybrid"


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
