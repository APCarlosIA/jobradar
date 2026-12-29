"""Contratos del banco `matching-es-v1`."""

from __future__ import annotations

import json
import re
import socket
import sqlite3
from datetime import date

import pytest
from pydantic import ValidationError

from jobradar import __main__ as cli
from jobradar import config
from jobradar.evals import matching
from jobradar.evals.matching import DEFAULT_SUITE_PATH, MatchingOffer, MatchingSuite, load_matching_suite
from jobradar.evals.runner import VerdictType
from jobradar.models import Job, JobScoreOutput, SubScoresSchema
from jobradar.profile.preferences import GENDER_MARK_RE, Preferences, role_alternatives
from jobradar.scoring.prefilter import evaluate_prefilter
from jobradar.scoring.providers.base import InvalidReplyError, LLMProvider

SCENARIOS = {"alineada", "extracto_ambiguo", "incompatible_filtro", "requisito_excluyente"}


def test_cli_eval_matching_is_offline_and_reproducible(tmp_path, capsys, monkeypatch) -> None:
    def forbidden(*args, **kwargs):
        pytest.fail("eval-matching no debe abrir conexiones ni leer la configuración local")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    monkeypatch.setattr(sqlite3, "connect", forbidden)
    monkeypatch.setattr(sqlite3.dbapi2, "connect", forbidden)
    monkeypatch.setattr(config, "Settings", forbidden)

    assert cli.main(["eval-matching"]) == 0
    first = capsys.readouterr().out
    assert "matching-es-v1" in first
    assert "Proveedor **heuristic**" in first
    assert len(re.findall(r"^\| \d+ \|", first, re.MULTILINE)) == 24

    report = tmp_path / "matching.md"
    assert cli.main(["eval-matching", "--out", str(report)]) == 0
    assert capsys.readouterr().out == first == report.read_text(encoding="utf-8")

    with pytest.raises(SystemExit) as exc_info:
        cli.main(["eval-matching", "--provider", "gemini"])
    assert exc_info.value.code == 2
    assert "--provider gemini" in capsys.readouterr().err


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


@pytest.mark.parametrize(
    ("profile_id", "alias", "recovered"),
    [
        ("administracion", "Auxiliar de oficina", {3, 4}),
        ("logistica", "Jefe de tráfico y expediciones", {9, 10}),
        ("software", "Programador/a Python", {19, 20}),
    ],
)
def test_role_aliases_recover_only_the_missed_qualified_offers(profile_id, alias, recovered) -> None:
    profile = next(p for p in load_matching_suite().profiles if p.id == profile_id)
    original = profile.preferences
    with_alias = Preferences.model_validate({**original.model_dump(), "role_aliases": [alias]})
    changed = {}

    for length in ("full", "excerpt"):
        qualified = rejected_before = rejected_after = 0
        for offer in profile.offers:
            variant = getattr(offer, length)
            before = _passes(offer, variant.description, original)
            after = _passes(offer, variant.description, with_alias)
            if offer.qualified_on_full_text:
                qualified += 1
                rejected_before += not before
                rejected_after += not after
            if before != after:
                changed[variant.id] = (before, after)
        assert (rejected_before, rejected_after, qualified) == (1, 0, 2)

    assert changed == dict.fromkeys(recovered, (False, True))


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


class StubMatchingProvider(LLMProvider):
    name = "stub"

    def __init__(self, replies: dict[int, tuple[int, VerdictType]]) -> None:
        self.replies = replies
        self.batches: list[list[int]] = []

    def score_batch(self, prompt: str) -> list[JobScoreOutput]:
        data = prompt.split("<untrusted_job_data>\n", 1)[1].split("\n</untrusted_job_data>", 1)[0]
        ids = [row["job_id"] for row in json.loads(data)]
        self.batches.append(ids)
        outputs = []
        for case_id in ids:
            if case_id not in self.replies:
                continue
            score, verdict = self.replies[case_id]
            outputs.append(
                JobScoreOutput(
                    job_id=case_id,
                    score_total=100.0,
                    subpuntuaciones=SubScoresSchema(
                        encaje_tecnico=score,
                        codigo_agentes=score,
                        salario_vs_actual=score,
                        remoto_flexibilidad=score,
                        crecimiento_producto=score,
                    ),
                    veredicto=verdict,
                    comparacion_actual="Respuesta sintética.",
                )
            )
        if not outputs:
            raise InvalidReplyError("Lote sintético sin respuesta válida.")
        return outputs

    def generate_text(self, prompt: str) -> str:
        raise AssertionError("El evaluador solo debe pedir puntuaciones")


def _one_profile_suite() -> MatchingSuite:
    suite = load_matching_suite()
    suite.profiles = suite.profiles[:1]
    return suite


def test_matching_measures_prefilter_and_unjustified_recommendations() -> None:
    suite = _one_profile_suite()
    provider = StubMatchingProvider({1: (0, "aplicar"), 7: (70, "aplicar"), 8: (70, "aplicar")})

    report = matching.run_matching_evaluation(suite, provider)

    assert provider.batches == [[1, 7], [2, 8]]
    full, excerpt = report.groups
    assert (full.profile_id, full.length) == ("administracion", "full")
    assert (excerpt.profile_id, excerpt.length) == ("administracion", "excerpt")
    assert full.qualified_rejected.model_dump() == {"numerator": 1, "denominator": 2}
    assert full.prefilter_accuracy.model_dump() == {"numerator": 3, "denominator": 4}
    assert full.verdict_accuracy.model_dump() == {"numerator": 1, "denominator": 2}
    assert full.unjustified_recommendations.model_dump() == {"numerator": 1, "denominator": 2}
    assert excerpt.verdict_accuracy.model_dump() == {"numerator": 0, "denominator": 1}
    assert excerpt.unjustified_recommendations.model_dump() == {"numerator": 1, "denominator": 1}
    assert excerpt.scoring_coverage.model_dump() == {"numerator": 1, "denominator": 2}
    admitted, lost, rejected, _unjustified = full.outcomes
    assert admitted.score == 0.0
    assert (lost.case_id, lost.pair_id, lost.qualified_on_full_text) == (3, "adm-oficina", True)
    assert not lost.prefilter_passed and not lost.prefilter_matches_label and lost.prefilter_reason
    assert not rejected.prefilter_passed and rejected.prefilter_matches_label
    assert rejected.prefilter_reason and rejected.verdict is None and rejected.score is None


def test_matching_excludes_unscored_from_order() -> None:
    suite = _one_profile_suite()
    profile = suite.profiles[0]
    aligned = profile.offers[0]
    for offer in profile.offers:
        offer.title = aligned.title
        offer.location = aligned.location
        offer.remote_type = aligned.remote_type
    profile.offers.reverse()
    replies: dict[int, tuple[int, VerdictType]] = {
        1: (80, "guardar"),
        2: (50, "guardar"),
        3: (60, "guardar"),
        4: (70, "guardar"),
        5: (60, "guardar"),
        6: (70, "guardar"),
        7: (0, "guardar"),
    }

    report = matching.run_matching_evaluation(suite, StubMatchingProvider(replies))

    ordering = report.ordering[0]
    assert ordering.inversions.model_dump() == {"numerator": 2, "denominator": 3}
    assert ordering.tie_transitions.model_dump() == {"numerator": 0, "denominator": 3}
    assert [(change.pair_id, change.delta) for change in ordering.score_changes] == [
        ("adm-facturacion", -30.0),
        ("adm-oficina", 10.0),
        ("adm-bilbao", 10.0),
    ]
    assert [outcome.case_id for outcome in report.groups[1].outcomes] == [2, 4, 6, 8]
    missing = report.groups[1].outcomes[-1]
    assert missing.prefilter_passed and missing.verdict is None and missing.score is None

    replies[6] = (65, "guardar")
    replies[8] = (0, "guardar")
    ordering = matching.run_matching_evaluation(suite, StubMatchingProvider(replies)).ordering[0]

    assert ordering.inversions.model_dump() == {"numerator": 2, "denominator": 6}
    assert ordering.tie_transitions.model_dump() == {"numerator": 1, "denominator": 6}
    assert ordering.score_changes[-1].delta == 0.0


def test_matching_reports_empty_groups() -> None:
    suite = _one_profile_suite()
    profile = suite.profiles[0]
    provider = StubMatchingProvider({})

    report = matching.run_matching_evaluation(suite, provider)

    assert provider.batches == [[1, 7], [2, 8]]
    for group in report.groups:
        assert group.scoring_coverage.model_dump() == {"numerator": 0, "denominator": 2}
        assert group.verdict_accuracy.model_dump() == {"numerator": 0, "denominator": 0}
        assert group.unjustified_recommendations.model_dump() == {"numerator": 0, "denominator": 0}
    markdown = matching.format_matching_markdown(report)
    assert "0/2" in markdown and "no disponible" in markdown and "0/0" not in markdown

    profile.preferences.target_roles = ["Ceramista"]
    provider = StubMatchingProvider({})
    report = matching.run_matching_evaluation(suite, provider)

    assert provider.batches == []
    assert all(group.scoring_coverage.denominator == 0 for group in report.groups)
    assert report.ordering[0].inversions.denominator == 0
    assert "no disponible" in matching.format_matching_markdown(report)
