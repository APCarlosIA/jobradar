# Variantes explícitas de título (`role_aliases`): plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Permitir que el usuario configure variantes explícitas de título (`role_aliases`) para el prefiltro y los filtros locales de fuentes sin inflar las búsquedas externas, y demostrar la recuperación de las ofertas aptas perdidas en `matching-es-v1`.

**Architecture:** Extender `Preferences` con `role_aliases` y un helper `all_target_roles()`; conectar ese helper en `evaluate_prefilter`, filtros locales de `regional.py` y `hackernews.py`, y opcionalmente en `prompts.py` cuando haya alias; exponer el campo en `/profile` y documentarlo en ambos README.

**Tech Stack:** Python 3.12, Pydantic, FastAPI/Jinja2, YAML, pytest y Ruff.

**Spec:** [Variantes explícitas de título (`role_aliases`)](../specs/2026-12-29-role-aliases-design.md).

## Global Constraints

- Sin dependencias nuevas, ejecución local sin red ni credenciales, Python 3.12.
- `search_terms()`, `search_queries()` y las consultas HTTP de ECyL nunca deben leer ni enviar `role_aliases`.
- `src/jobradar/evals/matching_dataset.json` permanece congelado sin cambios.
- Empezar únicamente con autorización de implementación. Crear un worktree de Orca para el plan y usar su `progress.md` de Superpowers. Un escritor por worktree. Revisión independiente de cada tarea y revisión final de la rama. Sin push ni merge.

## Mapa de cambios

| Ruta | Responsabilidad |
|---|---|
| `src/jobradar/profile/preferences.py` | Campo `role_aliases` y helper `all_target_roles()`. |
| `src/jobradar/scoring/prefilter.py` | Evaluar títulos contra `prefs.all_target_roles()` manteniendo exclusiones. |
| `src/jobradar/sources/regional.py`, `src/jobradar/sources/hackernews.py` | Filtrado local post-descarga con `prefs.all_target_roles()` sin alterar consultas externas de ECyL. |
| `src/jobradar/scoring/prompts.py` | Incluir variantes aceptadas solo si `prefs.role_aliases` no está vacío. |
| `src/jobradar/web/routes.py`, `src/jobradar/web/templates/profile.html` | Entrada, guardado y conservación de `role_aliases` en `/profile`. |
| `tests/test_preferences.py`, `tests/test_prefilter.py`, `tests/test_sources.py`, `tests/test_matching_eval.py`, `tests/test_web.py` | Contratos TDD, regresiones de exclusión y prueba contrafactual sobre `matching-es-v1`. |
| `README.md`, `README.en.md` | Documentar `role_aliases` y su aislamiento de búsquedas externas. |

### Task 1: Modelo `Preferences.role_aliases`, prefiltro y fuentes locales

**Archivos:** modificar `src/jobradar/profile/preferences.py`, `src/jobradar/scoring/prefilter.py`, `src/jobradar/sources/regional.py`, `src/jobradar/sources/hackernews.py`, `src/jobradar/scoring/prompts.py` y sus pruebas (`tests/test_preferences.py`, `tests/test_prefilter.py`, `tests/test_sources.py`, `tests/test_matching_eval.py`).

- [ ] Escribir pruebas RED que cubran:
  - Carga retrocompatible de YAML sin `role_aliases`, limpieza de entradas vacías y deduplicación en `prefs.all_target_roles()`.
  - Aislamiento: `search_terms()` y `search_queries()` ignoran `role_aliases`.
  - `evaluate_prefilter` admite títulos que coinciden con `role_aliases` y sigue rechazando `EXCLUDED_LEVEL_RE`, ubicación, modalidad, `dealbreakers` y `blacklist_companies`.
  - Filtros locales de `regional.py` y `hackernews.py` admiten títulos por `role_aliases`, mientras que la consulta externa de ECyL solo usa `target_roles`.
  - `prompts.py` no cambia cuando `role_aliases=[]` e incluye las variantes cuando está poblado.
  - Contrafactual sobre `matching-es-v1` (en memoria, sin tocar el JSON): añadir los 3 alias baja las aptas descartadas de 1/2 a 0/2 por perfil sin cambiar las otras 18 decisiones.
- [ ] Ejecutar las pruebas seleccionadas con `uv run pytest -q` y verificar RED.
- [ ] Implementar `role_aliases` y `all_target_roles()` en `preferences.py`, actualizar `prefilter.py`, `regional.py`, `hackernews.py` y `prompts.py`.
- [ ] Ejecutar `uv run pytest -q` sobre los archivos afectados y `uv run ruff check src tests`. Confirmar GREEN y crear commit local.

### Task 2: Formulario `/profile`, documentación y verificación integral

**Archivos:** modificar `src/jobradar/web/routes.py`, `src/jobradar/web/templates/profile.html`, `tests/test_web.py`, `README.md` y `README.en.md`.

- [ ] Escribir pruebas RED en `tests/test_web.py` que verifiquen:
  - `GET /profile` muestra el campo `role_aliases` con los valores guardados.
  - `POST /profile` guarda `role_aliases` en `preferences.yaml` y los conserva en la respuesta 400 si falla otra validación (p. ej. salario inválido).
  - Un perfil con `role_aliases` vacío sigue guardándose sin error (campo opcional).
- [ ] Ejecutar `uv run pytest -q tests/test_web.py -k profile` y verificar RED.
- [ ] Añadir el campo `role_aliases` en `profile.html` y su lectura/persistencia en `profile_save` (`routes.py`). Documentar brevemente el campo y su aislamiento respecto a búsquedas externas en `README.md` y `README.en.md`.
- [ ] Ejecutar `uv run ruff check src tests`, `uv run pytest -q` y `git diff --check`. Confirmar que `matching_dataset.json` y `eval-matching` siguen intactos. Crear commit local y preparar revisión independiente final.
