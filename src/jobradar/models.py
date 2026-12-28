"""Modelos ORM (SQLAlchemy) y esquemas de validación (Pydantic)."""

from __future__ import annotations

import json
from datetime import datetime, UTC
from typing import Literal

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from jobradar.db import Base


def utcnow() -> datetime:
    """Devuelve la hora actual en UTC."""
    return datetime.now(UTC)


KANBAN_STATES = ("nueva", "interesante", "aplicada", "entrevista", "descartada")
SCORING_STATES = ("pending_prefilter", "filtered_out", "pending_score", "scored", "score_failed")
PROJECT_STATUSES = ("propuesto", "en_curso", "completado", "descartado")
PROJECT_DIFFICULTIES = ("basico", "intermedio", "avanzado")


class Job(Base):
    """Oferta de empleo normalizada y su evaluación frente al perfil."""

    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(80), index=True)
    external_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    canonical_url: Mapped[str | None] = mapped_column(String(500), unique=True, nullable=True)
    dedup_key: Mapped[str] = mapped_column(String(300), unique=True, index=True)

    title: Mapped[str] = mapped_column(String(250), index=True)
    company: Mapped[str] = mapped_column(String(180), index=True)
    location: Mapped[str] = mapped_column(String(180), default="Desconocida")
    remote_type: Mapped[str] = mapped_column(String(30), default="unknown", index=True)
    description: Mapped[str] = mapped_column(Text, default="")

    salary_min: Mapped[int | None] = mapped_column(Integer, nullable=True)
    salary_max: Mapped[int | None] = mapped_column(Integer, nullable=True)
    salary_currency: Mapped[str] = mapped_column(String(10), default="EUR")
    salary_is_estimated: Mapped[bool] = mapped_column(Boolean, default=False)

    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

    kanban_status: Mapped[str] = mapped_column(String(30), default="nueva", index=True)
    notes: Mapped[str] = mapped_column(Text, default="")

    scoring_status: Mapped[str] = mapped_column(String(30), default="pending_prefilter", index=True)
    prefilter_reason: Mapped[str | None] = mapped_column(String(250), nullable=True)

    score_total: Mapped[float | None] = mapped_column(Float, nullable=True, index=True)
    subscores_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    reasons_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    risks_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    skills_missing_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    verdict: Mapped[str | None] = mapped_column(String(30), nullable=True, index=True)
    comparison_sentence: Mapped[str | None] = mapped_column(Text, nullable=True)
    role_summary: Mapped[str | None] = mapped_column(Text, nullable=True)

    scored_by_provider: Mapped[str | None] = mapped_column(String(40), nullable=True)
    scored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    score_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    score_attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)

    generated_docs: Mapped[list[GeneratedDoc]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )

    def _cached_json(self, key: str, raw: str | None, empty_factory):
        cache_attr = f"_json_cache_{key}"
        cached = self.__dict__.get(cache_attr)
        if cached is not None and cached[0] == raw:
            return cached[1]
        parsed = json.loads(raw) if raw else empty_factory()
        self.__dict__[cache_attr] = (raw, parsed)
        return parsed

    @property
    def subscores(self) -> dict[str, int]:
        return self._cached_json("subscores", self.subscores_json, dict)

    @property
    def reasons(self) -> list[str]:
        return self._cached_json("reasons", self.reasons_json, list)

    @property
    def risks(self) -> list[str]:
        return self._cached_json("risks", self.risks_json, list)

    @property
    def skills_missing(self) -> list[str]:
        return self._cached_json("skills_missing", self.skills_missing_json, list)

    @property
    def effective_date(self) -> datetime | None:
        return self.posted_at or self.fetched_at

    @property
    def age_days(self) -> int | None:
        ref = self.effective_date
        if ref is None:
            return None
        ref_utc = ref.astimezone(UTC) if ref.tzinfo else ref.replace(tzinfo=UTC)
        delta = utcnow() - ref_utc
        return max(0, delta.days)


class SourceRun(Base):
    """Registro de ejecución de cada fuente de ofertas."""

    __tablename__ = "source_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_name: Mapped[str] = mapped_column(String(80), index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="ok")
    fetched_count: Mapped[int] = mapped_column(Integer, default=0)
    inserted_count: Mapped[int] = mapped_column(Integer, default=0)
    duplicate_count: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)


class LlmUsage(Base):
    """Contador diario de uso y estado de cuota por proveedor LLM."""

    __tablename__ = "llm_usage"
    __table_args__ = (UniqueConstraint("provider", "usage_date", name="uq_llm_usage_provider_date"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(String(40), index=True)
    usage_date: Mapped[str] = mapped_column(String(10), index=True)
    requests_count: Mapped[int] = mapped_column(Integer, default=0)
    jobs_scored_count: Mapped[int] = mapped_column(Integer, default=0)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    quota_reset_info: Mapped[str | None] = mapped_column(String(160), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class GeneratedDoc(Base):
    """Documentos generados (carta de presentación o CV adaptado) para una oferta."""

    __tablename__ = "generated_docs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    doc_type: Mapped[str] = mapped_column(String(30))
    content_md: Mapped[str] = mapped_column(Text)
    provider: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    job: Mapped[Job] = relationship(back_populates="generated_docs")


class ProjectProposal(Base):
    """Propuesta de proyecto personal generada por IA para cerrar gaps del perfil."""

    __tablename__ = "project_proposals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(220))
    summary: Mapped[str] = mapped_column(Text)
    difficulty: Mapped[str] = mapped_column(String(30), default="intermedio")
    estimated_hours: Mapped[int] = mapped_column(Integer, default=16)

    target_gaps_json: Mapped[str] = mapped_column(Text, default="[]")
    tech_stack_json: Mapped[str] = mapped_column(Text, default="[]")
    learning_outcomes_json: Mapped[str] = mapped_column(Text, default="[]")
    milestones_json: Mapped[str] = mapped_column(Text, default="[]")
    portfolio_pitch: Mapped[str] = mapped_column(Text, default="")

    status: Mapped[str] = mapped_column(String(30), default="propuesto", index=True)
    provider: Mapped[str] = mapped_column(String(40), default="gemini")
    analyzed_jobs_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    def _cached_json(self, key: str, raw: str | None):
        cache_attr = f"_json_cache_{key}"
        cached = self.__dict__.get(cache_attr)
        if cached is not None and cached[0] == raw:
            return cached[1]
        parsed = json.loads(raw) if raw else []
        self.__dict__[cache_attr] = (raw, parsed)
        return parsed

    @property
    def target_gaps(self) -> list[str]:
        return self._cached_json("target_gaps", self.target_gaps_json)

    @property
    def tech_stack(self) -> list[str]:
        return self._cached_json("tech_stack", self.tech_stack_json)

    @property
    def learning_outcomes(self) -> list[str]:
        return self._cached_json("learning_outcomes", self.learning_outcomes_json)

    @property
    def milestones(self) -> list[str]:
        return self._cached_json("milestones", self.milestones_json)


class SubScoresSchema(BaseModel):
    """Desglose de las 5 subpuntuaciones (0-100 cada una)."""

    encaje_tecnico: int = Field(ge=0, le=100)
    codigo_agentes: int = Field(ge=0, le=100)
    salario_vs_actual: int = Field(ge=0, le=100)
    remoto_flexibilidad: int = Field(ge=0, le=100)
    crecimiento_producto: int = Field(ge=0, le=100)


class JobScoreOutput(BaseModel):
    """Esquema estricto devuelto por el proveedor LLM para una oferta dentro del lote."""

    job_id: int
    score_total: float = Field(ge=0, le=100)
    subpuntuaciones: SubScoresSchema
    razones: list[str] = Field(default_factory=list)
    riesgos: list[str] = Field(default_factory=list)
    skills_que_faltan: list[str] = Field(default_factory=list)
    veredicto: Literal["aplicar", "guardar", "descartar"]
    comparacion_actual: str = Field(min_length=5)
    salario_estimado_min: int | None = None
    salario_estimado_max: int | None = None
    de_que_va: str | None = None

    @field_validator("de_que_va", mode="before")
    @classmethod
    def clip_role_summary(cls, value: object) -> str | None:
        """Es un extra: si falta o llega mal, la puntuación vale igual."""
        if not isinstance(value, str):
            return None
        # Un medio carácter suelto (surrogate) impediría guardar la puntuación
        return value.encode("utf-8", "ignore").decode().strip()[:600] or None

    @field_validator("salario_estimado_min", "salario_estimado_max")
    @classmethod
    def drop_absurd_salary(cls, value: int | None) -> int | None:
        """SQLite no admite enteros enormes; perder la estimación no invalida la puntuación."""
        return value if value is not None and 0 <= value <= 10_000_000 else None

    @field_validator("razones")
    @classmethod
    def trim_reasons(cls, value: list[str]) -> list[str]:
        return [r.strip() for r in value if r.strip()][:3]


class ProjectProposalOutput(BaseModel):
    """Esquema estructurado devuelto por el LLM para una propuesta de proyecto personal."""

    titulo: str = Field(min_length=3, max_length=220)
    resumen: str = Field(min_length=10)
    dificultad: Literal["basico", "intermedio", "avanzado"] = "intermedio"
    horas_estimadas: int = Field(default=16, ge=1, le=300)
    gaps_cubiertos: list[str] = Field(default_factory=list)
    stack_tecnologico: list[str] = Field(default_factory=list)
    que_aprenderas: list[str] = Field(default_factory=list)
    hitos: list[str] = Field(default_factory=list)
    como_venderlo_cv: str = Field(default="")

    @field_validator("dificultad", mode="before")
    @classmethod
    def normalize_difficulty(cls, value: str) -> str:
        if not isinstance(value, str):
            return "intermedio"
        cleaned = value.strip().lower().replace("á", "a")
        if cleaned in ("basico", "intermedio", "avanzado"):
            return cleaned
        return "intermedio"

    @field_validator("gaps_cubiertos", "stack_tecnologico", "que_aprenderas", "hitos", mode="before")
    @classmethod
    def clean_str_list(cls, value: object) -> list[str]:
        if not isinstance(value, list):
            return []
        return [str(item).strip() for item in value if str(item).strip()]
