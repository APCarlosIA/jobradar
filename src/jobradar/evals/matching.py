"""Banco sintético `matching-es-v1`: prefiltro, puntuación y orden con descripción completa o extracto."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from jobradar.evals.runner import VerdictType
from jobradar.profile.builder import ProfileSummary
from jobradar.profile.preferences import Preferences

DEFAULT_SUITE_PATH = Path(__file__).resolve().parent / "matching_dataset.json"

ScenarioType = Literal["alineada", "extracto_ambiguo", "incompatible_filtro", "requisito_excluyente"]


class MatchingVariant(BaseModel):
    """Una longitud de descripción con las etiquetas que justifica su texto visible."""

    model_config = ConfigDict(extra="forbid")  # los metadatos viven solo en la oferta base

    id: int
    description: str = Field(min_length=1)
    expected_prefilter_pass: bool
    expected_verdicts: list[VerdictType] = Field(min_length=1)
    justification: str = Field(min_length=1)


class MatchingOffer(BaseModel):
    """Oferta base: metadatos comunes a sus variantes completa y extracto."""

    model_config = ConfigDict(extra="forbid")

    pair_id: str
    scenario: ScenarioType
    qualified_on_full_text: bool
    title: str
    company: str
    location: str
    remote_type: str
    salary_min: int | None = None
    salary_max: int | None = None
    posted_at: date
    full: MatchingVariant
    excerpt: MatchingVariant

    @model_validator(mode="after")
    def validate_excerpt(self) -> MatchingOffer:
        if len(self.excerpt.description) > 500:
            raise ValueError(f"{self.pair_id}: el extracto supera 500 caracteres")
        if self.excerpt.description not in self.full.description:
            raise ValueError(f"{self.pair_id}: el extracto no figura en el texto completo")
        return self


class MatchingProfile(BaseModel):
    """Perfil ficticio con preferencias fijas y sus ofertas."""

    id: str
    summary: ProfileSummary
    preferences: Preferences
    offers: list[MatchingOffer] = Field(min_length=4)


class MatchingSuite(BaseModel):
    """Banco versionado de perfiles y pares etiquetados."""

    name: str
    reference_date: date
    profiles: list[MatchingProfile] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_unique_ids(self) -> MatchingSuite:
        offers = [offer for profile in self.profiles for offer in profile.offers]
        for label, ids in (
            ("perfil", [p.id for p in self.profiles]),
            ("par", [o.pair_id for o in offers]),
            ("caso", [v.id for o in offers for v in (o.full, o.excerpt)]),
        ):
            if len(ids) != len(set(ids)):
                raise ValueError(f"ID de {label} repetido")
        return self


def load_matching_suite(path: Path | None = None) -> MatchingSuite:
    """Carga y valida `matching_dataset.json` empaquetado junto a `jobradar.evals`."""
    return MatchingSuite.model_validate_json((path or DEFAULT_SUITE_PATH).read_text(encoding="utf-8"))
