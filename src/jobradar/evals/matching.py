"""Banco sintético `matching-es-v1`: prefiltro, puntuación y orden con descripción completa o extracto."""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from itertools import combinations
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from jobradar.evals.runner import CaseOutcome, EvalCase, EvalDataset, VerdictType, run_evaluation
from jobradar.models import Job
from jobradar.profile.builder import ProfileSummary
from jobradar.profile.preferences import Preferences
from jobradar.scoring.prefilter import evaluate_prefilter
from jobradar.scoring.providers.base import LLMProvider

DEFAULT_SUITE_PATH = Path(__file__).resolve().parent / "matching_dataset.json"

ScenarioType = Literal["alineada", "extracto_ambiguo", "incompatible_filtro", "requisito_excluyente"]
DescriptionLength = Literal["full", "excerpt"]
_LENGTH_LABELS: dict[DescriptionLength, str] = {"full": "Completa", "excerpt": "Extracto"}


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


class MatchingCount(BaseModel):
    numerator: int
    denominator: int


class MatchingOutcome(BaseModel):
    profile_id: str
    pair_id: str
    length: DescriptionLength
    case_id: int
    qualified_on_full_text: bool
    expected_prefilter_pass: bool
    prefilter_passed: bool
    prefilter_reason: str | None
    expected_verdicts: list[VerdictType]
    verdict: str | None = None
    score: float | None = None

    @property
    def prefilter_matches_label(self) -> bool:
        return self.prefilter_passed == self.expected_prefilter_pass


class MatchingGroup(BaseModel):
    profile_id: str
    length: DescriptionLength
    prefilter_accuracy: MatchingCount
    qualified_rejected: MatchingCount
    scoring_coverage: MatchingCount
    verdict_accuracy: MatchingCount
    unjustified_recommendations: MatchingCount
    outcomes: list[MatchingOutcome]


class MatchingScoreChange(BaseModel):
    pair_id: str
    full_score: float
    excerpt_score: float

    @property
    def delta(self) -> float:
        return round(self.excerpt_score - self.full_score, 1)


class MatchingOrdering(BaseModel):
    profile_id: str
    inversions: MatchingCount
    tie_transitions: MatchingCount
    score_changes: list[MatchingScoreChange]


class MatchingReport(BaseModel):
    suite_name: str
    reference_date: date
    provider_name: str
    model_name: str
    groups: list[MatchingGroup]
    ordering: list[MatchingOrdering]


def _evaluate_group(profile: MatchingProfile, length: DescriptionLength, provider: LLMProvider) -> MatchingGroup:
    outcomes: dict[int, MatchingOutcome] = {}
    cases: list[EvalCase] = []
    variants = [(offer.full if length == "full" else offer.excerpt, offer) for offer in profile.offers]
    variants.sort(key=lambda item: item[0].id)
    for variant, offer in variants:
        job = Job(
            id=variant.id,
            source="eval",
            dedup_key=f"eval|{variant.id}",
            title=offer.title,
            company=offer.company,
            location=offer.location,
            remote_type=offer.remote_type,
            description=variant.description,
            salary_min=offer.salary_min,
            salary_max=offer.salary_max,
            salary_currency="EUR",
            posted_at=datetime.combine(offer.posted_at, time.min, tzinfo=UTC),
        )
        passed, reason = evaluate_prefilter(job, profile.preferences)
        outcomes[variant.id] = MatchingOutcome(
            profile_id=profile.id,
            pair_id=offer.pair_id,
            length=length,
            case_id=variant.id,
            qualified_on_full_text=offer.qualified_on_full_text,
            expected_prefilter_pass=variant.expected_prefilter_pass,
            prefilter_passed=passed,
            prefilter_reason=reason,
            expected_verdicts=variant.expected_verdicts,
        )
        if passed:
            cases.append(
                EvalCase(
                    id=job.id,
                    category="borderline",
                    title=job.title,
                    company=job.company,
                    location=job.location,
                    remote_type=job.remote_type,
                    description=job.description,
                    salary_min=job.salary_min,
                    salary_max=job.salary_max,
                    expected_verdicts=variant.expected_verdicts,
                    min_score=0.0,
                    max_score=100.0,
                    expected_rank_tier=1,
                )
            )

    returned: list[CaseOutcome] = []
    if cases:
        dataset = EvalDataset(name=profile.id, summary=profile.summary, preferences=profile.preferences, cases=cases)
        returned = [result for result in run_evaluation(provider, dataset).outcomes if result.returned]
        for result in returned:
            outcome = outcomes[result.case_id]
            outcome.verdict = result.verdict
            outcome.score = result.score_total

    qualified = [outcome for outcome in outcomes.values() if outcome.qualified_on_full_text]
    unjustified = sum(result.verdict == "aplicar" and not result.verdict_ok for result in returned)
    return MatchingGroup(
        profile_id=profile.id,
        length=length,
        prefilter_accuracy=MatchingCount(
            numerator=sum(outcome.prefilter_matches_label for outcome in outcomes.values()), denominator=len(outcomes)
        ),
        qualified_rejected=MatchingCount(
            numerator=sum(not outcome.prefilter_passed for outcome in qualified), denominator=len(qualified)
        ),
        scoring_coverage=MatchingCount(numerator=len(returned), denominator=len(cases)),
        verdict_accuracy=MatchingCount(
            numerator=sum(result.verdict_ok for result in returned), denominator=len(returned)
        ),
        unjustified_recommendations=MatchingCount(numerator=unjustified, denominator=len(returned)),
        outcomes=list(outcomes.values()),
    )


def _compare_order(full: MatchingGroup, excerpt: MatchingGroup) -> MatchingOrdering:
    excerpt_scores = {outcome.pair_id: outcome.score for outcome in excerpt.outcomes}
    changes: list[MatchingScoreChange] = []
    for outcome in full.outcomes:
        excerpt_score = excerpt_scores[outcome.pair_id]
        if outcome.score is not None and excerpt_score is not None:
            changes.append(
                MatchingScoreChange(pair_id=outcome.pair_id, full_score=outcome.score, excerpt_score=excerpt_score)
            )

    comparisons = inversions = tie_transitions = 0
    for first, second in combinations(changes, 2):
        full_diff = first.full_score - second.full_score
        excerpt_diff = first.excerpt_score - second.excerpt_score
        comparisons += 1
        inversions += full_diff * excerpt_diff < 0
        tie_transitions += (full_diff == 0) != (excerpt_diff == 0)
    return MatchingOrdering(
        profile_id=full.profile_id,
        inversions=MatchingCount(numerator=inversions, denominator=comparisons),
        tie_transitions=MatchingCount(numerator=tie_transitions, denominator=comparisons),
        score_changes=changes,
    )


def run_matching_evaluation(suite: MatchingSuite, provider: LLMProvider) -> MatchingReport:
    """Mide el prefiltro y la puntuación por perfil y longitud, y compara el orden entre longitudes."""
    groups: list[MatchingGroup] = []
    ordering: list[MatchingOrdering] = []
    for profile in sorted(suite.profiles, key=lambda item: item.id):
        full = _evaluate_group(profile, "full", provider)
        excerpt = _evaluate_group(profile, "excerpt", provider)
        groups.extend((full, excerpt))
        ordering.append(_compare_order(full, excerpt))
    return MatchingReport(
        suite_name=suite.name,
        reference_date=suite.reference_date,
        provider_name=provider.name,
        model_name=str(getattr(provider, "model", provider.name)),
        groups=groups,
        ordering=ordering,
    )


def _format_count(count: MatchingCount) -> str:
    return f"{count.numerator}/{count.denominator}" if count.denominator else "no disponible"


def _markdown_row(*cells: str) -> str:
    escaped = [cell.replace("|", r"\|").replace("\n", " ") for cell in cells]
    return "| " + " | ".join(escaped) + " |"


def _decision(passed: bool) -> str:
    return "Admitida" if passed else "Descartada"


def format_matching_markdown(report: MatchingReport) -> str:
    """Presenta los resultados sin tiempos de ejecución."""
    lines = [
        f"# Evaluación del matching ({report.suite_name})",
        "",
        f"Fecha de referencia del banco **{report.reference_date.isoformat()}**",
        "",
        f"Proveedor **{report.provider_name}** · Modelo **{report.model_name}**",
    ]
    if report.provider_name == "heuristic":
        lines += [
            "",
            "Con `heuristic`, el veredicto, la nota y el orden solo verifican el flujo de evaluación. "
            "Únicamente los hallazgos del prefiltro pueden justificar cambios de producción.",
        ]
    lines += [
        "",
        "## Métricas por perfil y longitud",
        "",
        "La cobertura se calcula sobre las ofertas enviadas a puntuación. La exactitud del veredicto y las recomendaciones "
        "injustificadas se calculan sobre las respuestas válidas.",
        "",
        "| Perfil | Descripción | Descartes por reglas | Enviadas a puntuación | Respuestas válidas | Sin respuesta válida | "
        "Cobertura del puntuador | Decisiones de prefiltro correctas | Aptas descartadas por el prefiltro | "
        "Exactitud del veredicto | Recomendaciones injustificadas |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for group in report.groups:
        coverage = group.scoring_coverage
        lines.append(
            _markdown_row(
                group.profile_id,
                _LENGTH_LABELS[group.length],
                str(len(group.outcomes) - coverage.denominator),
                str(coverage.denominator),
                str(coverage.numerator),
                str(coverage.denominator - coverage.numerator),
                _format_count(coverage),
                _format_count(group.prefilter_accuracy),
                _format_count(group.qualified_rejected),
                _format_count(group.verdict_accuracy),
                _format_count(group.unjustified_recommendations),
            )
        )

    lines.extend(("", "## Resultados por caso"))
    for group in report.groups:
        lines += [
            "",
            f"### {group.profile_id} · {_LENGTH_LABELS[group.length]}",
            "",
            "| ID | Par | Apta según el texto completo | Prefiltro esperado | Prefiltro observado | Motivo del descarte | "
            "Veredictos aceptables | Veredicto | Nota |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
        for outcome in group.outcomes:
            lines.append(
                _markdown_row(
                    str(outcome.case_id),
                    outcome.pair_id,
                    "Sí" if outcome.qualified_on_full_text else "No",
                    _decision(outcome.expected_prefilter_pass),
                    _decision(outcome.prefilter_passed),
                    outcome.prefilter_reason or "—",
                    ", ".join(outcome.expected_verdicts),
                    outcome.verdict or "—",
                    f"{outcome.score:.1f}" if outcome.score is not None else "—",
                )
            )

    lines += [
        "",
        "## Cambios de orden",
        "",
        "| Perfil | Inversiones | Transiciones de empate |",
        "| --- | --- | --- |",
    ]
    for order in report.ordering:
        lines.append(
            _markdown_row(order.profile_id, _format_count(order.inversions), _format_count(order.tie_transitions))
        )

    lines += [
        "",
        "## Cambios de nota por par",
        "",
        "| Perfil | Par | Completa | Extracto | Diferencia (extracto menos completa) |",
        "| --- | --- | --- | --- | --- |",
    ]
    for order in report.ordering:
        for change in order.score_changes:
            lines.append(
                _markdown_row(
                    order.profile_id,
                    change.pair_id,
                    f"{change.full_score:.1f}",
                    f"{change.excerpt_score:.1f}",
                    f"{change.delta:+.1f}",
                )
            )
    return "\n".join(lines) + "\n"
