# Plan de Implementación — Job Radar

**Spec:** [2026-12-19-job-radar-design.md](../specs/2026-12-19-job-radar-design.md)  
**Metodología:** TDD por fases con commits pequeños (`APCarlosIA@users.noreply.github.com`).

---

## Fase 1 — Esqueleto, DB, fixtures y UI base
- **T1.1:** Inicializar repo Git (con `user.name=APCarlosIA`, `user.email=APCarlosIA@users.noreply.github.com`), `.gitignore`, `.env.example`, `pyproject.toml` (Python 3.12, `uv`), `run.sh`.
- **T1.2:** Configuración (`src/jobradar/config.py`) y base de datos SQLite (`db.py`, `models.py`: `Job`, `SourceRun`, `LlmUsage`, `GeneratedDoc`).
- **T1.3:** Fixtures (`fixtures/sample_jobs.json`, `fixtures/linkedin_alert_sample.eml`) + carga inicial idempotente si la DB está vacía.
- **T1.4:** App FastAPI (`web/app.py`, `web/routes.py`) en `127.0.0.1:8000` con plantilla base oscura (`base.html` + `dashboard.html` con HTMX + Tailwind).
- **Verificación Fase 1:** `pytest tests/test_web.py` (salud `/`, carga de fixtures, sin duplicar en doble arranque).

## Fase 2 — Perfil y anonimización
- **T2.1:** Plantillas `config/preferences.example.yaml`, `config/companies.yaml` y `profile/preferences.yaml` local (salario actual/objetivo/meta, pesos 20/25/25/15/15).
- **T2.2:** Tests TDD (`tests/test_profile.py`) para extracción (`pypdf` + markdown) y anonimización (`sanitizer.py`: oculta nombre, email, teléfono, dirección, LinkedIn; mantiene ciudad, puesto/empresa actual y URLs GitHub).
- **T2.3:** Implementación de `profile/extractor.py`, `profile/sanitizer.py`, `profile/builder.py` y CLI `python -m jobradar profile build`.
- **Verificación Fase 2:** `pytest tests/test_profile.py` + ejecución real de `profile build` con datos de ejemplo.

## Fase 3 — Fuentes de ofertas e ingesta con deduplicación
- **T3.1:** Tests TDD (`tests/test_dedup.py`, `tests/test_linkedin_parser.py`) para normalización/deduplicación y parser de `.eml`/`.html` de LinkedIn.
- **T3.2:** Interfaz `JobSource` (`sources/base.py` con verificación `robots.txt` y rate limit) + plugins abiertos (`remoteok.py`, `remotive.py`, `himalayas.py`, `weworkremotely.py`, `adzuna.py`) y ATS (`ats.py`: Greenhouse, Lever, Ashby).
- **T3.3:** `sources/linkedin_email.py` (carpeta `inbox/` + IMAP opcional) y `sources/manual.py` (URL/texto).
- **T3.4:** `ingestion/dedup.py` e `ingestion/pipeline.py` (aislamiento de fallos por fuente y registro en `source_runs`).
- **Verificación Fase 3:** `pytest tests/test_dedup.py tests/test_linkedin_parser.py` y test de idempotencia.

## Fase 4 — Prefiltro, puntuación por lotes y proveedores IA
- **T4.1:** Tests TDD (`tests/test_prefilter.py`, `tests/test_scoring_schema.py`, `tests/test_providers.py`) con mocks de `AgyCliProvider` (incluida detección de cuota agotada y reset), `GeminiApiProvider` y `GroqProvider`.
- **T4.2:** `scoring/prefilter.py` (reglas baratas: lista negra, dealbreakers, ubicación/remoto, keywords).
- **T4.3:** `scoring/providers/` (`base.py`, `agy_cli.py`, `gemini_api.py`, `groq_api.py`) y `scoring/prompts.py` + `scoring/scorer.py` (lotes de 20-30, caché `hash(oferta+perfil)`, cálculo ponderado determinista, degradación elegante a `pending_score`).
- **Verificación Fase 4:** `pytest tests/test_prefilter.py tests/test_scoring_schema.py tests/test_providers.py`.

## Fase 5 — Interfaz web completa y generación de documentos
- **T5.1:** Dashboard completo (`/`): filtros HTMX en vivo (fuente, ubicación, remoto, score mínimo, estado, búsqueda), selector de proveedor para **"Puntuar ahora"**, botón **"Refrescar fuentes"**, banner de estado/errores y contador de cuota.
- **T5.2:** Vista de detalle (`/jobs/{id}`): desglose de las 5 subpuntuaciones, frase comparativa, razones, riesgos, skills faltantes, kanban + notas, y botones **"Generar carta de presentación"** / **"Adaptar CV"** (`generation/writer.py`).
- **T5.3:** Vistas `/manual` (añadir oferta por URL/texto) y `/gaps` (agregado de skills faltantes en ofertas top).
- **T5.4:** APScheduler opcional (`AUTO_REFRESH_ENABLED=false` por defecto; si se activa, solo permite `GeminiApiProvider` y nunca `AgyCliProvider`).
- **Verificación Fase 5:** `pytest` completo (incluyendo rutas HTMX, kanban, gaps y guardarraíl del scheduler).

## Fase 6 — README, verificación E2E y `./run.sh`
- **T6.1:** `README.md` en español (instalación, configuración, privacidad/datos hacia Gemini en EEE, riesgo de ToS de `agy`, cómo añadir fuentes y proveedores).
- **T6.2:** Verificación E2E real arrancando `./run.sh` y comprobando `http://127.0.0.1:8000` (dashboard, detalle, gaps, manual) con petición HTTP real.
