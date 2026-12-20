# Plan de Corrección de Auditoría (T1–T7) — Job Radar

> **For agentic workers:** Seguir TDD estricto (`test-driven-development`) por bloque, verificación antes de cada cierre (`verification-before-completion`) y commits pequeños con `APCarlosIA@users.noreply.github.com`.

**Goal:** Corregir los 22 hallazgos (`H-01` a `H-22`) documentados en `REVISION_JOB_RADAR.md`, incorporar quick wins 1–3 y ejecutar una re-auditoría independiente (`REVISION_JOB_RADAR_v2.md`).

**Architecture:** Intervenciones mínimas y localizadas por capas (config/entorno, perfil/prompts, seguridad/ingesta, scoring/persistencia, web/HTMX, observabilidad/docs), manteniendo intactos los 59 tests existentes y actualizando las specs SDD.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy 2.0 (SQLite), Pydantic v2, HTMX + Jinja2 + Tailwind, pytest, ruff, uv.

**Spec:** [docs/specs/2026-12-19-job-radar-design.md](../specs/2026-12-19-job-radar-design.md) y [REVISION_JOB_RADAR.md](../../REVISION_JOB_RADAR.md)

## Global Constraints
- Rama de trabajo: `fix/auditoria-2026-12` (nunca `master`/`main`).
- Sin push, sin `git filter-repo` y sin cambiar visibilidad del repo sin confirmación explícita.
- Sin PII ni secretos en código, tests, fixtures, docs, logs ni mensajes de commit.
- Sin llamadas reales a APIs LLM ni modificación del buzón IMAP; usar mocks y copia aislada de `jobradar.db`.
- Copia de seguridad previa de `jobradar.db` antes de cualquier migración.

## Tareas (T1–T7 + Fase 2 + Fase 3)

### T1 — Privacidad, Git y commits base (`H-01`, `H-21`)
- [ ] Ordenar en commits coherentes los 15 archivos modificados + 6 fuentes nuevas pendientes en working tree.
- [ ] `git rm --cached docs/.DS_Store` (`.DS_Store` ya figura en `.gitignore`; verificar que esté presente).
- [ ] Sustituir todos los datos personales reales en `docs/`, `config/preferences.example.yaml`, `src/jobradar/profile/builder.py`, `src/jobradar/profile/preferences.py`, `src/jobradar/scoring/prompts.py` y `tests/` por placeholders genéricos.
- [ ] Verificar con `git grep` que no queda PII y correr `pytest`. Commit `fix(H-01,H-21): ...`.
- [ ] Dejar preparados (sin ejecutar) los comandos de reescritura de historial / visibilidad para decisión del usuario.

### T2 — Entorno local, `PORT` y `ruff` (`H-13`)
- [ ] Añadir `ruff>=0.8.0` a `[dependency-groups] dev` en `pyproject.toml`.
- [ ] Recrear `.venv` con `uv sync --python 3.12` para reparar shebangs rotos.
- [ ] Hacer que `run.sh` y `base.html` respeten `PORT` de `.env` (por defecto `8000`).
- [ ] Verificar `.venv/bin/uvicorn --version`, `pytest` y `ruff check`. Commit `fix(H-13): ...`.

### T3 — Perfil, prompts, writer y gaps (`H-02`, `H-08`, `H-12`, `H-19`)
- [ ] Tests TDD que reproduzcan: truncado de `projects.md`/`linkedin.md` en `writer.py`/`projects.py`, omisión de `skills_missing`/`reasons`/`risks` en `writer.py`, interpolación dinámica de salario/ciudades en `prompts.py`, normalización de alias de skills en `get_top_jobs_and_gaps`, lectura de `seniority` desde `preferences.yaml` y comportamiento de `remote_min_preference`.
- [ ] Añadir secciones estructuradas (`cv_text`, `linkedin_text`, `projects_text`) en `ProfileSummary` (o límite amplio sin cortar secciones) para que `writer.py` y `projects.py` reciban siempre proyectos y LinkedIn completos.
- [ ] Inyectar `skills_missing`, `reasons`, `risks` y `comparison_sentence` en `build_generation_prompt` + soporte para `doc_type="gap_plan"` (quick win 2: plan rápido de preparación/cierre de gaps para la oferta).
- [ ] Interpolar `prefs.salary` y `allowed_cities` en `prompts.py`; añadir `seniority` a `Preferences`; conectar `remote_min_preference` en `prefilter.py` y eliminar el parámetro muerto `use_llm` en `builder.py`.
- [ ] Normalizar case/alias (`k8s`→`Kubernetes`, `docker`→`Docker`, etc.) en `get_top_jobs_and_gaps`.
- [ ] `pytest` + `ruff` + commit `fix(H-02,H-08,H-12,H-19): ...`.

### T4 — Seguridad, sanitizer, parser y prefiltro (`H-04`, `H-05`, `H-06`, `H-10`, `H-11`, `H-16`)
- [ ] Tests TDD fallando para cada bug: `sanitizer.py` (`C/C++`, años `2021 2022 2023`), `is_allowed_by_robots` fail-closed y bloqueo de `linkedin.com` en `manual.py`, `canonicalize_url("javascript:...")` rechazado y bloqueo SSRF de IPs privadas/loopback, `parse_salary("30.000 €")` / `"30.000"` / `"45,5"`, `EXCLUDED_TITLE_RE` con `"AI Engineer, Finance"` / `"Legal AI Engineer"`, `dealbreakers` con límites de palabra y negaciones, `infer_remote_type` con negaciones (`"no remote"`), y `build_dedup_key` + `TRACKING_PARAMS`.
- [ ] Implementar fixes mínimos y verificar que todos pasan. Commit `fix(H-04,H-05,H-06,H-10,H-11,H-16): ...`.

### T5 — Scoring, Gemini structured output y SQLite WAL (`H-07`, `H-09`, `H-17`, `H-20`)
- [ ] Copia de seguridad de `jobradar.db` en `scratch/` antes de tocar esquema.
- [ ] Tests TDD para: `max_batches=1` con `AgyCliProvider` (y banner con pendientes), validación elemento a elemento en `extract_json_array`, `response_schema` + `temperature=0.0` en `GeminiApiProvider`, SQLite WAL + `busy_timeout`, migración ligera idempotente (`ensure_schema_migrations`), datetimes UTC consistentes y `compute_score_hash` con `PROMPT_VERSION`, salario y `description[:3200]` + actualización de salario estimado.
- [ ] Implementar fixes, verificar migración sobre copia de `jobradar.db`, correr `pytest` y commitear `fix(H-07,H-09,H-17,H-20): ...`.

### T6 — Paginación, PRG y mejoras UX web (`H-03`, `H-18`, Quick wins 2–3)
- [ ] Tests TDD para: paginación en `/` y `/jobs/partial` (`page`, `per_page`, `total_jobs` real), PRG `303` en `POST /jobs/{id}/generate`, filtro `source`, ordenación `sort` (`score`, `recent`, `salary`), cambio rápido de estado kanban desde tarjeta (`POST /jobs/{id}/kanban`), descarga `.md` (`GET /jobs/{id}/docs/{doc_id}/download`).
- [ ] Actualizar `routes.py`, `dashboard.html`, `partials/job_list.html` y `job_detail.html` (con botones Copiar, Descargar `.md`, botón "Plan de cierre de gaps", estados de carga en acciones largas y confirmación al borrar propuestas en `gaps.html`).
- [ ] Verificar tamaño de payload en copia real de `jobradar.db` (<200 KB vs 5,83 MB). Commit `fix(H-03,H-18): ...`.

### T7 — Logging, ATS, IMAP, tests y documentación (`H-14`, `H-15`, `H-21`, `H-22`)
- [ ] Añadir `logging` estándar en `ats.py`, `pipeline.py`, `scorer.py`, `scheduler.py`, `builder.py`, `linkedin_email.py`.
- [ ] Registrar errores parciales por empresa en `ATSSource` (`last_errors`) y reflejarlos en `SourceRun.error_message` sin abortar el resto.
- [ ] Cambiar IMAP en `linkedin_email.py` para mover correos procesados a carpeta `JobRadar/Processed` (post-commit en `pipeline.py` mediante hook `on_ingested`) en lugar de borrar antes del commit.
- [ ] Añadir tests faltantes: `generation/writer.py`, `web/scheduler.py` (`run_scheduled_refresh`), `sources/manual.py` (URL + robots + SSRF), `ingestion/pipeline.py` (fallo aislado y rollback).
- [ ] Mejorar accesibilidad básica (`for`/`id`, `aria-label`) en templates.
- [ ] Limpiar avisos de `ruff` relevantes (incluido `F401` en `tests/test_scoring_schema.py`).
- [ ] Actualizar `README.md`, `config/companies.yaml` y `docs/specs/2026-12-19-job-radar-design.md`. Commit `fix(H-14,H-15,H-21,H-22): ...`.

### Fase 2 y Fase 3 — Backlog, verificación integral y re-auditoría independiente
- [ ] Crear `docs/backlog.md` con las mejoras de medio plazo e ideas grandes priorizadas.
- [ ] Ejecutar verificación completa (pytest, ruff, arranque en copia de DB, repro de bugs, `git grep` PII).
- [ ] Lanzar subagente independiente (`research`) para auditoría desde cero → guardar en `REVISION_JOB_RADAR_v2.md`.
- [ ] Generar `docs/CHANGELOG_AUDITORIA.md` con tabla `H-01`…`H-22`, commits y tests.
