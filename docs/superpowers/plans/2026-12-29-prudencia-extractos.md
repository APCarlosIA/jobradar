# Prudencia ante descripciones incompletas: plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Evitar recomendaciones injustificadas (`aplicar`) y notas infladas cuando una oferta llega como extracto incompleto o sin requisitos visibles, sin penalizar ofertas breves pero completas.

**Architecture:** Añadir una regla semántica general de prudencia en `build_batch_scoring_messages` (`src/jobradar/scoring/prompts.py`), elevar `PROMPT_VERSION` a `"v4"`, cubrir el contrato en `tests/test_prompts.py` y verificar el impacto real sobre `matching-es-v1` con Antigravity OAuth (`useG1Credits=false`).

**Tech Stack:** Python 3.12, pytest, Ruff, Antigravity CLI (`gemini-helium-medium`, cuota base).

**Spec:** [Prudencia del puntuador ante descripciones incompletas](../specs/2026-12-29-prudencia-extractos-design.md).

## Global Constraints

- Sin dependencias nuevas, Python 3.12, sin reglas específicas de casos del banco.
- No modificar `evaluate_prefilter`, `compute_weighted_score`, el esquema JSON de salida ni `src/jobradar/evals/matching_dataset.json`.
- Empezar únicamente con autorización de implementación. Crear un worktree de Orca para el plan y usar su `progress.md` de Superpowers. Un escritor por worktree. Revisión independiente y revisión final de la rama. Sin push ni merge.

## Mapa de cambios

| Ruta | Responsabilidad |
|---|---|
| `src/jobradar/scoring/prompts.py` | Regla de prudencia ante descripciones incompletas y `PROMPT_VERSION = "v4"`. |
| `tests/test_prompts.py` | Pruebas TDD del contrato del prompt y de la versión `"v4"`. |
| `README.md`, `README.en.md` | Nota breve sobre prudencia ante extractos incompletos. |

### Task 1: Regla de prudencia en el prompt, pruebas TDD y documentación

**Archivos:** modificar `src/jobradar/scoring/prompts.py`, `tests/test_prompts.py`, `README.md` y `README.en.md`.

- [ ] Escribir pruebas RED en `tests/test_prompts.py` comprobando:
  - `PROMPT_VERSION == "v4"`.
  - `build_batch_scoring_messages` incluye la instrucción de no usar `"aplicar"`, registrar el riesgo y moderar `encaje_tecnico` cuando la descripción sea incompleta/cortada o omita tareas/requisitos esenciales.
  - Incluye la aclaración de no penalizar ofertas breves que sí detallen tareas y requisitos concretos.
  - Sigue respetando el comportamiento de `role_aliases` (sin cambios cuando está vacío).
- [ ] Ejecutar `uv run pytest -q tests/test_prompts.py` y verificar RED.
- [ ] Implementar el cambio en `src/jobradar/scoring/prompts.py` (`PROMPT_VERSION = "v4"` y regla general en `REGLAS OBLIGATORIAS DE VEREDICTO Y SALARIO`) y añadir una nota breve en `README.md` y `README.en.md`.
- [ ] Ejecutar `uv run ruff check src tests`, `uv run pytest -q`, `git diff --check`, `uv run python -m jobradar eval` y `uv run python -m jobradar eval-matching`. Confirmar GREEN y crear commit local.

### Task 2: Validación comparativa real sobre `matching-es-v1` (sin cambios de código)

**Archivos:** solo artefacto de evaluación en `.superpowers/sdd/2026-12-29-prudencia-extractos/matching-es-v1-agy-v4.md` (git-ignored).

- [ ] Ejecutar `run_matching_evaluation` sobre `matching-es-v1` (con los 3 `role_aliases` en memoria) usando `gemini-helium-medium` con `--settings '{"useG1Credits": false}'` (cuota base, coste 0).
- [ ] Comparar resultados `v3` vs `v4` (recomendaciones injustificadas, exactitud en completas y extractos completos, notas de los 3 extractos sin requisitos e inversiones de orden) y registrar el veredicto en `progress.md`.
