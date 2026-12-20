# Spec de Diseño — Job Radar

**Fecha:** 2026-12-19  
**Estado:** Implementado y auditado (actualizado en `fix/auditoria-2026-12`)  
**Brief de origen:** [docs/brief.md](../brief.md)

---

## 1. Objetivo y alcance
**Job Radar** es una aplicación web **100 % local** (`127.0.0.1:8000`) que recopila ofertas de empleo desde múltiples fuentes abiertas, portales de empresas y alertas de LinkedIn por correo/archivo, las filtra por reglas y las puntúa contra el perfil profesional del candidato para identificar puestos claramente mejores que el actual (más salario, más código/agentes, más remoto y mayor crecimiento en producto).

---

## 2. Arquitectura y estructura de carpetas

```text
JobOffers/
├── run.sh                      # Instala deps con uv, inicializa DB/fixtures y lanza uvicorn en 127.0.0.1:8000
├── pyproject.toml              # Python 3.12, dependencias (uv)
├── .env.example                # Variables de entorno documentadas (sin secretos)
├── .gitignore                  # Excluye .env, profile/, inbox/, *.db, .venv/, __pycache__/
├── README.md                   # Documentación en español (instalación, privacidad, ToS agy/Gemini, plugins)
├── config/
│   ├── companies.yaml          # Lista configurable de empresas Greenhouse / Lever / Ashby
│   └── preferences.example.yaml# Plantilla pública de preferencias
├── profile/                    # (git-ignorado) Datos reales del usuario
│   ├── cv.pdf / cv.md
│   ├── linkedin.md
│   ├── projects.md
│   ├── preferences.yaml        # Salario actual/objetivo/meta, seniority, pesos, ubicaciones, listas
│   └── profile_summary.json    # Resumen estructurado cacheado
├── inbox/                      # (git-ignorado) Archivos .eml / .html de alertas LinkedIn
├── fixtures/                   # Datos de ejemplo para arranque sin API keys + tests
│   ├── sample_jobs.json
│   └── linkedin_alert_sample.eml
├── docs/
│   ├── brief.md
│   ├── specs/
│   └── plans/
├── src/jobradar/
│   ├── __init__.py
│   ├── __main__.py             # CLI: `python -m jobradar profile build | serve`
│   ├── config.py               # Settings (.env + YAML)
│   ├── db.py                   # Engine SQLite, sesiones y creación de tablas
│   ├── models.py               # Modelos SQLAlchemy + esquemas Pydantic
│   ├── profile/
│   │   ├── extractor.py        # Lectura de cv.pdf (pypdf), linkedin.md, projects.md
│   │   ├── sanitizer.py        # Oculta nombre, email, teléfono, dirección, LinkedIn URL; conserva ciudad, puesto/empresa actual y URLs GitHub
│   │   └── builder.py          # Genera profile_summary.json (con LLM o fallback determinista)
│   ├── sources/
│   │   ├── base.py             # Interfaz `JobSource.fetch() -> list[RawJob]` + `robots.txt` / rate limit
│   │   ├── remoteok.py         # API JSON pública
│   │   ├── remotive.py         # API JSON pública
│   │   ├── himalayas.py        # API JSON pública
│   │   ├── weworkremotely.py   # RSS público
│   │   ├── adzuna.py           # API REST ES (requiere ADZUNA_APP_ID/KEY en .env; skip limpio si falta)
│   │   ├── ats.py              # Greenhouse, Lever y Ashby (endpoints públicos JSON desde companies.yaml)
│   │   ├── linkedin_email.py   # Parser de alertas LinkedIn desde `inbox/` (.eml/.html) e IMAP
│   │   └── manual.py           # Entrada manual por URL (fetch respetuoso) o texto pegado
│   ├── ingestion/
│   │   ├── dedup.py            # Deduplicación por URL canónica y (empresa, título normalizado, ubicación)
│   │   └── pipeline.py         # Ejecuta fuentes seleccionadas con aislamiento de errores y registro de RunLog
│   ├── scoring/
│   │   ├── prefilter.py        # Reglas baratas: lista negra, dealbreakers, ubicación/remoto, keywords
│   │   ├── prompts.py          # Prompt de lote (20-30 ofertas) + esquema JSON estricto
│   │   ├── scorer.py           # Orquestación por lotes, caché (hash oferta+perfil), cálculo ponderado, degradación elegante
│   │   └── providers/
│   │       ├── base.py         # Interfaz `LLMProvider` + excepción `QuotaExhaustedError`
│   │       ├── agy_cli.py      # Subproceso `agy -p --output-format json` (solo manual, sin retries/loops/cron)
│   │       ├── gemini_api.py   # SDK `google-genai`, structured output, rate limit + backoff
│   │       └── groq_api.py     # Respaldo opcional con SDK `groq` / HTTP
│   ├── generation/
│   │   └── writer.py           # Carta de presentación y CV adaptado (Markdown, solo hechos reales del perfil)
│   └── web/
│       ├── app.py              # FastAPI app + lifespan + APScheduler (desactivado por defecto)
│       ├── routes.py           # Rutas HTML (HTMX) y acciones POST
│       ├── templates/          # Jinja2 + Tailwind CDN (modo oscuro sobrio)
│       └── static/             # CSS mínimo propio si hace falta
└── tests/
    ├── test_dedup.py
    ├── test_linkedin_parser.py
    ├── test_prefilter.py
    ├── test_scoring_schema.py
    ├── test_providers.py
    └── test_web.py
```

---

## 3. Decisiones de diseño clave

1. **Proveedores de IA (`LLMProvider`) y política de refrescos:**
   - Todos los refrescos (ingesta y puntuación) son **manuales por defecto** (`AUTO_REFRESH_ENABLED=false` en `.env.example`). Si el usuario activa el refresco automático cada 6 h en `.env`, APScheduler **prohíbe explícitamente** usar `AgyCliProvider` y solo permite `GeminiApiProvider`.
   - `AgyCliProvider`: ejecuta `agy -p --output-format json` (modelo `AGY_MODEL`) como subproceso único por clic manual (`max_batches=1`) cuando el usuario pulsa **"Puntuar ahora"** con `agy` seleccionado. Sí consume de la suscripción de Google asociada al login local de `agy`. Si `agy` no está instalado, no está autenticado o devuelve mensaje de cuota agotada (extrayendo hora/fecha de reset si aparece), lanza `QuotaExhaustedError`, se detiene de inmediato sin reintentos y deja las ofertas restantes como `pending_score`.
   - `GeminiApiProvider` (`google-genai`, `response_schema` + `temperature=0`) y `GroqProvider` (respaldo opcional): usan sus respectivas API keys de `.env`.
   - Cada oferta puntuada guarda `scored_by_provider`, `scored_at` y `score_hash` (hash versión de prompt + oferta + salario + perfil) para caché.

2. **Modelo de puntuación (5 subpuntuaciones, suma = 100):**
   - `encaje_tecnico`: **20**
   - `codigo_agentes`: **25**
   - `salario_vs_actual`: **25** (referencia configurable en `profile/preferences.yaml`: salario actual, mínimo objetivo y meta a 3 años)
   - `remoto_flexibilidad`: **15**
   - `crecimiento_producto`: **15**
   - `score_total` se recalcula deterministamente en Python a partir de las 5 subpuntuaciones y los pesos de `preferences.yaml` (validando que sumen 100).
   - Si la oferta no indica salario, el modelo devuelve rango estimado y `salary_is_estimated = true` (mostrado en la UI siempre con etiqueta **"Estimado"**).

3. **Privacidad y anonimización (`sanitizer.py`):**
   - Antes de enviar el perfil a cualquier proveedor, se eliminan: nombre completo, email, teléfono, dirección exacta y URL personal de LinkedIn.
   - Se conservan: ubicación general (`Ciudad, España`), puesto y empresa actual configurados en `preferences.yaml`, formación, experiencia, proyectos y URLs de repositorios de GitHub.

4. **Base de datos SQLite (`jobradar.db`):**
   - `jobs`: datos normalizados, fuente, URL canónica, dedup key, salario (min/max/moneda/estimado), estado kanban (`nueva`, `interesante`, `aplicada`, `entrevista`, `descartada`), notas, estado de puntuación (`pending_prefilter`, `filtered_out`, `pending_score`, `scored`), `score_total`, subpuntuaciones JSON, razones, riesgos, `skills_missing` JSON, `verdict`, `comparison_sentence`, `scored_by_provider`, `score_hash`.
   - `source_runs`: timestamp, fuente, estado (`ok`/`error`), ofertas nuevas, duplicadas, mensaje de error.
   - `llm_usage`: proveedor, fecha, peticiones, tokens/ofertas puntuadas, último error/reset de cuota.
   - `generated_docs`: borradores guardados (`cover_letter`, `adapted_cv`, `gap_plan`) por oferta.
   - `project_proposals`: propuestas de proyectos personales generadas con IA para cerrar gaps.
   - SQLite configurado en modo `WAL` + `busy_timeout=5000` + migraciones aditivas idempotentes en `init_db()`.

5. **Interfaz web (HTMX + Jinja2 + Tailwind, modo oscuro sobrio):**
   - **Dashboard (`/`)**: tarjetas paginadas (50 por página) con ordenación (`score`, `recent`, `salary`), filtros (fuente, ubicación, remoto, score mínimo, estado, veredicto, antigüedad, búsqueda), cambio rápido de estado kanban, selector de proveedor para **"Puntuar ahora"**, botón **"Refrescar fuentes"**, banner de última ejecución/errores y contador de uso/cuota.
   - **Detalle (`/jobs/{id}`)**: descripción original, desglose visual de las 5 subpuntuaciones, frase comparativa vs puesto actual, razones, riesgos, skills faltantes, selector de estado kanban + notas, botones **"Generar carta"**, **"Adaptar CV"** y **"Plan de gaps"** (con patrón PRG, copiar al portapapeles y descarga `.md`).
   - **Añadir manual (`/manual`)**: formulario para URL (bloqueando `linkedin.com`, esquemas no-HTTP(S) y hosts locales/privados) o texto de oferta.
   - **Gaps (`/gaps`)**: ranking normalizado de `skills_que_faltan` en las ofertas top (score ≥ 65 o estado `interesante`/`aplicada`/`entrevista`) y generador de propuestas de proyectos personales con seguimiento de estado.

---

## 4. Riesgos detectados y mitigaciones
- **`agy` CLI no detectado en el `PATH` actual:** durante la verificación inicial del entorno `agy` no estaba en el `PATH`. Se implementará verificación previa en `AgyCliProvider` con mensaje accionable en la UI, y los tests usarán mocks de subproceso.
- **Términos de uso de `agy` y nivel gratuito de Gemini:** se documentarán explícitamente en el `README.md` (riesgo sobre cuenta Google con `agy`; condiciones EEE del nivel gratuito de Gemini).
- **Arranque sin API keys:** `run.sh` cargará `fixtures/sample_jobs.json` si la DB está vacía para que la app sea usable y visualizable desde el minuto 0.
