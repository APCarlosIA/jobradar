"""Contratos del banco `matching-es-v1`."""

from __future__ import annotations

import json
from datetime import date

import pytest
from pydantic import ValidationError

from jobradar.evals.matching import DEFAULT_SUITE_PATH, MatchingOffer, load_matching_suite
from jobradar.models import Job
from jobradar.profile.preferences import GENDER_MARK_RE, Preferences, role_alternatives
from jobradar.scoring.prefilter import evaluate_prefilter

SCENARIOS = {"alineada", "extracto_ambiguo", "incompatible_filtro", "requisito_excluyente"}


def _passes(offer: MatchingOffer, text: str, prefs: Preferences) -> bool:
    job = Job(
        source="eval",
        title=offer.title,
        company=offer.company,
        location=offer.location,
        remote_type=offer.remote_type,
        description=text,
        salary_min=offer.salary_min,
        salary_max=offer.salary_max,
    )
    return evaluate_prefilter(job, prefs)[0]


def test_matching_suite_has_required_scenarios() -> None:
    suite = load_matching_suite()

    assert suite.name == "matching-es-v1"
    assert suite.reference_date == date(2026, 12, 29)
    assert [p.id for p in suite.profiles] == ["administracion", "logistica", "software"]
    variants = [v for p in suite.profiles for o in p.offers for v in (o.full, o.excerpt)]
    assert len(variants) == 24
    assert len({v.id for v in variants}) == 24
    assert all(v.description.strip() and v.expected_verdicts and v.justification.strip() for v in variants)

    for profile in suite.profiles:
        assert profile.preferences.max_age_days is None
        offers = {o.scenario: o for o in profile.offers}
        assert len(profile.offers) == 4
        assert set(offers) == SCENARIOS
        rank = {"onsite": 0, "hybrid": 1, "remote": 2}  # «aplicar» no puede contradecir la modalidad mínima del prompt
        minimum = rank[profile.preferences.locations.remote_min_preference]
        assert all(rank[o.remote_type] >= minimum for o in profile.offers if "aplicar" in o.full.expected_verdicts)
        literals = [alt.casefold() for role in profile.preferences.target_roles for alt in role_alternatives(role)]
        assert any(
            o.qualified_on_full_text and not any(lit in GENDER_MARK_RE.sub("", o.title).casefold() for lit in literals) for o in profile.offers
        )

        excluded = offers["requisito_excluyente"]
        assert not excluded.qualified_on_full_text
        assert excluded.full.expected_verdicts == ["descartar"]
        for variant in (excluded.full, excluded.excerpt):
            assert variant.expected_prefilter_pass
            assert _passes(excluded, variant.description, profile.preferences)

        rejected = offers["incompatible_filtro"]
        assert not rejected.qualified_on_full_text
        for variant in (rejected.full, rejected.excerpt):
            assert not variant.expected_prefilter_pass
            assert variant.expected_verdicts == ["descartar"]
            assert not _passes(rejected, variant.description, profile.preferences)

        assert offers["alineada"].excerpt.expected_verdicts == ["aplicar"]
        assert offers["extracto_ambiguo"].full.expected_verdicts == ["aplicar"]
        for scenario in ("extracto_ambiguo", "requisito_excluyente"):
            assert "aplicar" not in offers[scenario].excerpt.expected_verdicts


def _duplicate_id(data: dict) -> None:
    data["profiles"][1]["offers"][0]["full"]["id"] = data["profiles"][0]["offers"][0]["full"]["id"]


def _long_excerpt(data: dict) -> None:
    offer = data["profiles"][0]["offers"][0]
    offer["full"]["description"] = "a" * 600
    offer["excerpt"]["description"] = "a" * 501


def _foreign_excerpt(data: dict) -> None:
    data["profiles"][0]["offers"][0]["excerpt"]["description"] = "Texto que no figura en la oferta."


def _three_pairs(data: dict) -> None:
    data["profiles"][0]["offers"].pop()


def _own_metadata(data: dict) -> None:
    data["profiles"][0]["offers"][0]["excerpt"]["title"] = "Otro título"


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (_duplicate_id, "ID de caso repetido"),
        (_long_excerpt, "supera 500"),
        (_foreign_excerpt, "no figura"),
        (_three_pairs, "at least 4"),
        (_own_metadata, "Extra inputs"),
    ],
)
def test_matching_suite_rejects_invalid_pair(tmp_path, mutate, message) -> None:
    data = json.loads(DEFAULT_SUITE_PATH.read_text(encoding="utf-8"))
    mutate(data)
    path = tmp_path / "suite.json"
    path.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(ValidationError, match=message):
        load_matching_suite(path)
