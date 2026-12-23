# JobOffers open source Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Que cualquiera instale JobOffers, escriba `joboffers`, complete su perfil, conecte su IA y puntúe ofertas de su profesión.

**Architecture:** Se amplía la app FastAPI/HTMX actual. Los recursos de solo lectura viajan en el wheel y los datos van a una carpeta de usuario. Un proveedor nuevo sobre `httpx` cubre API compatibles con OpenAI y modelos locales.

**Tech Stack:** Python 3.12, FastAPI, Jinja2, SQLAlchemy/SQLite, httpx, hatchling, uv, pytest.

**Spec:** `docs/superpowers/specs/2026-12-23-open-source-design.md`

## Global Constraints
- Sin dependencias nuevas. Servidor solo en `127.0.0.1`.
- Claves en local con permisos `0600`; nunca se devuelven al HTML ni aparecen en errores.
- El proveedor elegido es el único que recibe el perfil. Nombre desconocido = `ProviderError`.
- Desde un checkout se conservan las rutas actuales (`.env`, `jobradar.db`, `profile/`, `inbox/`).
- Ninguna prueba lee ni escribe el perfil, `.env` o la base de datos reales del autor.
- Interfaz y documentación en español. Commits pequeños en `feat/open-source`; no se hace push sin permiso.

## Review Focus
1. PDF escaneado sin texto: aviso claro, sin guardar un perfil vacío (Tarea 4).
2. Modelo local con poco contexto que recorta el prompt en silencio: la prueba de conexión lo detecta (Tareas 3 y 4).
3. Cambiar la URL de la API dejando la clave en blanco: la clave anterior no se envía al host nuevo (Tarea 4).
4. Puerto 8000 ocupado: mensaje legible, sin abrir en el navegador la app de otro (Tarea 1).
5. Puestos con tildes, símbolos o en español (`C++ Developer`, `Diseñador gráfico`): coinciden con títulos equivalentes (Tarea 2).

---

### Task 1: Datos protegidos e instalación desde cualquier carpeta

**Files:** Modify `.gitignore`, `pyproject.toml`, `src/jobradar/config.py`, `src/jobradar/__main__.py`, `Dockerfile`, `run.sh`, `.env.example`, `.github/workflows/ci.yml`, `tests/conftest.py`. Test: `tests/test_install.py`.

**Interfaces — Produces** (en `config.py`):
- `resolve_paths(source_root: Path, package_dir: Path, env: Mapping[str, str]) -> tuple[Path, Path]` → `(DATA_DIR, RESOURCE_DIR)`
- constantes `DATA_DIR`, `RESOURCE_DIR`, `ENV_FILE = DATA_DIR / ".env"`

Reglas: `JOBOFFERS_HOME` manda para los datos; si `source_root/pyproject.toml` existe, ambos son `source_root`; si no, datos en `~/.joboffers` y recursos en `package_dir/_data`.

- [ ] **Step 0: Aislar los tests, antes que nada.** `conftest.py` fija `JOBOFFERS_HOME` a un directorio temporal antes de importar `jobradar` y limpia `LLM_*`, `*_API_KEY`, `DEFAULT_LLM_PROVIDER` y `DATABASE_URL`. `test_suite_never_uses_repo_data`: `ENV_FILE` y la base de datos por defecto quedan fuera del repositorio.
- [ ] **Step 1: Tests que fallan**
  - `test_checkout_keeps_current_paths`: con `pyproject.toml`, devuelve `(root, root)`.
  - `test_installed_uses_home`: sin él, `(home/".joboffers", package_dir/"_data")`.
  - `test_home_override`: `JOBOFFERS_HOME=/x` → datos en `/x`.
  - `test_launch_rejects_busy_port`: con un socket escuchando en el puerto, `cmd_launch()` devuelve `1`, imprime el puerto y `PORT=` y no llama a `webbrowser.open` ni a `uvicorn.run`.
- [ ] **Step 2:** `uv run pytest tests/test_install.py -q` → FAIL.
- [ ] **Step 3: Implementar.**
  - Crear `DATA_DIR` con modo `0700` solo cuando está instalado. `cmd_launch` hace `chdir(DATA_DIR)` para conservar los `DATABASE_URL` relativos.
  - Wheel: `force-include` de `config` → `jobradar/_data/config` y `fixtures` → `jobradar/_data/fixtures`.
  - Sdist: lista explícita `src`, `config`, `fixtures`, `README.md`, `LICENSE`, `pyproject.toml`.
  - `.gitignore`: `*.db-wal`, `*.db-shm`, `*.db-journal`. Confirmar también la entrada ya pendiente de `ofertas.csv` e `informe.md`.
  - `cmd_launch` abre el navegador cuando `/health` responde, no tras una espera fija. `run.sh` termina en `exec uv run joboffers`.
  - Dockerfile: `JOBOFFERS_HOME=/data`; copiar `config` y `fixtures` antes de `uv sync`.
  - CI: construir el wheel, instalarlo en un entorno limpio y comprobar desde otra carpeta que `init-db` carga las ofertas de ejemplo.
- [ ] **Step 4:** `uv run pytest -q` → todo pasa. `uv build` y `unzip -l dist/*.whl` muestran `companies.yaml` y `sample_jobs.json`; ni wheel ni sdist contienen `.env`, `.db*`, `profile/` o `informe.md`.
- [ ] **Step 5:** Commit `feat: instalar joboffers fuera del repositorio`.

### Task 2: Filtro y búsquedas para cualquier puesto

**Files:** Modify `src/jobradar/scoring/prefilter.py`, `src/jobradar/profile/preferences.py`, `src/jobradar/profile/builder.py`, `config/preferences.example.yaml`, `src/jobradar/sources/{adzuna,jooble,infojobs,jsearch,jobicy,hackernews}.py`, `src/jobradar/web/routes.py`, `src/jobradar/generation/{writer,projects}.py`, `templates/manual.html`. Test: `tests/test_any_role.py`, `tests/test_prefilter.py`, `tests/test_sources.py`.

**Interfaces — Produces:**
- `preferences.search_terms(prefs: Preferences, limit: int = 5) -> list[str]`: puestos y después `want_more`, sin duplicados.
- `prefilter.matches_target_role(title: str, roles: list[str]) -> bool`

Algoritmo de coincidencia: normalizar tildes, mayúsculas, guiones y formas `o/a`, conservando `+`, `#` y `.`; unificar con un mapa corto ES/EN (datos/data, back-end/backend, diseñador/designer, enfermero/nurse…); quitar del puesto las palabras genéricas (engineer, developer, ingeniero, desarrollador, senior, junior…); exigir en el título todas las restantes. Si no queda ninguna (`Software Developer`), exigir la frase completa. Las exclusiones de título se evalúan tras quitar las palabras del puesto pedido: con objetivo DevOps pasa `DevOps Engineer` y se rechaza `Staff DevOps Engineer`.

- [ ] **Step 1: Tests que fallan**
  - Parametrizado, fuente `adzuna`, puesto = título: React Frontend Developer, DevOps Engineer, Data Engineer, Product Manager, Enfermera, Backend Engineer, C++ Developer, Diseñador gráfico → `(True, None)`.
  - Variantes: Backend Engineer ↔ `Back-end Developer (Python)`; Data Engineer ↔ `Ingeniero/a de Datos`; Enfermera ↔ `Enfermero/a`; Product Manager ↔ `Senior Product Manager, Growth`; Agente inmobiliario y Automation Engineer ↔ su propio título.
  - Sin puestos: el prefiltro no filtra por puesto y las fuentes con búsqueda no lanzan consultas.
  - El prompt de un Data Engineer sin `want_more` no contiene `AI Agents`.
  - Objetivo Data Engineer: rechaza `Enfermera` y `Staff Data Engineer`.
  - Objetivo AI Engineer: los tests existentes de reglas de IA pasan sin cambiar sus aserciones.
  - `compute_prefilter_prefs_hash` cambia al cambiar `target_roles`.
  - Con objetivo Data Engineer y Bilbao, las peticiones simuladas de Adzuna, Jooble, InfoJobs y JSearch contienen el puesto y ninguna contiene `Valencia`, `n8n` o `Power Platform`. JSearch hace como máximo 3 peticiones por búsqueda.
  - `Preferences()` y `ProfileSummary` no contienen `Valencia` ni `Informática`.
- [ ] **Step 2:** `uv run pytest tests/test_any_role.py -q` → FAIL.
- [ ] **Step 3: Implementar.** Se acepta la oferta si pasa `matches_target_role`, o si algún puesto coincide con `TITLE_DOMAIN_RE` y pasan las reglas de IA actuales. Los intereses de reserva y los textos de `RubricConfig` y la plantilla quedan neutros, sin premiar ingeniería ni IA. `/manual` no propone Valencia. El formulario sugiere escribir varias formas del puesto. Motivo de rechazo: `No coincide con tus puestos objetivo`. `_extract_skills` añade las tecnologías de `want_more` que aparezcan en el CV. La etiqueta visible «Código y agentes» pasa a «Trabajo que quieres»; la clave guardada no cambia.
- [ ] **Step 4:** `uv run pytest -q` → todo pasa.
- [ ] **Step 5:** Commit `feat: filtrar y buscar según los puestos de cada persona`.

### Task 3: API compatible con OpenAI y modelos locales

**Files:** Create `src/jobradar/scoring/providers/openai_compatible.py`. Modify `providers/__init__.py`, `config.py`, `scorer.py`, `web/scheduler.py`, `web/routes.py`, `templates/partials/macros.html`. Test: `tests/test_openai_compatible.py`, `tests/test_providers.py`, `tests/test_web.py`.

**Interfaces — Produces:**
- Ajustes `llm_base_url`, `llm_api_key`, `llm_model` (variables `LLM_*`, para no recoger por accidente un `OPENAI_API_KEY` del sistema).
- `OpenAICompatibleProvider(base_url: str, api_key: str, model: str, client: httpx.Client | None = None)`, `name = "compatible"`, propiedad `is_local: bool` (loopback).
- `LLMProvider.batch_size: int = 25`; en modelos locales, `3`. `score_pending_jobs` lo usa y no empieza lotes nuevos pasados 120 s.
- `providers.configured_providers() -> list[tuple[str, str]]` (nombre, etiqueta).
- `providers.is_default_configured() -> bool`: el proveedor **elegido** tiene lo necesario. Que `agy` esté en el PATH no basta si no se ha elegido.
- `LLMProvider.check_connection() -> None`: lanza `ProviderError` con un mensaje para la persona.

- [ ] **Step 1: Tests que fallan** (con `httpx.MockTransport`)
  - Envía `POST {base}/chat/completions` con modelo y mensajes de sistema y usuario; sin clave no hay cabecera `Authorization`.
  - Lee texto y tokens; 429 → `QuotaExhaustedError`; 401, conexión rechazada, tiempo agotado y JSON inesperado → `ProviderError` sin la clave en el mensaje.
  - `http://` solo se acepta en loopback; en otro host → `ProviderError`. No sigue redirecciones.
  - `check_connection` en local: el código va al inicio del mensaje de sistema, con unos 8.000 tokens en total; si la respuesta no lo trae → error que menciona el contexto. En remoto, un prompt corto.
  - La petición no incluye `max_tokens` ni `temperature` (hay modelos que los rechazan).
  - En loopback el cliente usa `trust_env=False`, para no pasar por un proxy.
  - `get_provider("desconocido")` → `ProviderError`; `get_provider("")` → el configurado.
  - POST de puntuar, generar, pack y proyectos sin `provider_name` usan el configurado; con uno desconocido muestran el error, sin 500.
  - Tarea programada: con `compatible` no se instancia Gemini aunque haya `GEMINI_API_KEY`; con `agy` no puntúa.
- [ ] **Step 2:** `uv run pytest tests/test_openai_compatible.py -q` → FAIL.
- [ ] **Step 3: Implementar.** Los formularios pasan de `Form("gemini")` a `Form("")`. Los desplegables muestran solo `configured_providers()`. Tiempo máximo: 120 s en remoto y 600 s en local.
- [ ] **Step 4:** `uv run pytest -q` → todo pasa.
- [ ] **Step 5:** Commit `feat: conectar APIs compatibles con OpenAI y modelos locales`.

### Task 4: Primer arranque en la web

**Files:** Create `src/jobradar/web/ai_settings.py` (guardado y validación), `templates/ai.html`. Modify `web/routes.py`, `templates/{base,profile,dashboard}.html`, `static/app.js`, `static/tailwind.css` si hay clases nuevas, `__main__.py`. Test: `tests/test_onboarding.py`.

**Interfaces — Consumes:** `ENV_FILE`, `configured_providers()`, `check_connection()`.
**Produces:** `save_ai_settings(values: dict[str, str], env_file: Path) -> None`; rutas `GET /ai`, `POST /ai`, `POST /ai/test`; campo `linkedin_file` en `POST /profile`.

Opciones de `/ai`: Gemini, Groq, suscripción de Google (`agy`), otra API (URL, clave, modelo), modelo local (Ollama `http://127.0.0.1:11434/v1`, LM Studio `http://127.0.0.1:1234/v1`). La página dice adónde se envía el perfil en cada caso que Claude y ChatGPT se conectan con clave de API, no con la suscripción, y que los modelos cloud de Ollama salen del equipo aunque la URL sea local.

- [ ] **Step 1: Tests que fallan**
  - `save_ai_settings` conserva comentarios y claves ajenas del `.env`, escribe de forma atómica, deja modo `0600` y rechaza saltos de línea. Ida y vuelta exacta con `#`, comillas y `${`.
  - `GET /ai` indica que hay clave guardada sin incluir su valor.
  - Clave en blanco conserva la anterior; si además cambia el host de `LLM_BASE_URL`, la borra.
  - Tras guardar, `get_provider("")` usa lo nuevo sin reiniciar.
  - `/ai/test` muestra éxito o el mensaje de `ProviderError`.
  - `linkedin_file` PDF con texto → `linkedin.md`; PDF sin texto, en CV o LinkedIn → 400 con aviso y sin tocar los archivos previos.
  - Primer `POST /profile` correcto sin IA configurada → 303 a `/ai`; con IA → `/profile` como ahora.
  - Sin perfil, el formulario no trae nombre, puestos, ciudades ni nivel de ejemplo; guardar sin puestos → 400.
  - `cmd_launch` abre `/profile` si no hay perfil, y `/` si lo hay.
- [ ] **Step 2:** `uv run pytest tests/test_onboarding.py -q` → FAIL.
- [ ] **Step 3: Implementar.** Una sola función valida los PDF de CV y LinkedIn (5 MB, cabecera, 30 páginas, texto). El `.env` se edita con `dotenv.set_key` (ya instalado con `pydantic-settings`) sobre una copia temporal y `os.replace`. Tras guardar la IA se llama a `get_settings.cache_clear()`. Si una variable del sistema tapa el valor del `.env`, la página lo avisa.
- [ ] **Step 4:** `uv run pytest -q` → todo pasa. Revisar `/profile` y `/ai` en el navegador, en móvil y escritorio, con datos ficticios.
- [ ] **Step 5:** Commit `feat: completar perfil e IA en el primer arranque`.

### Task 5: Publicación

**Files:** Modify `LICENSE`, `README.md`, `pyproject.toml`, `.env.example`. Delete: notas internas que no aportan a quien usa el proyecto. Create `CONTRIBUTING.md`.

- [ ] **Step 1:** `LICENSE` con el texto MIT y `Copyright (c) 2026 APCarlosIA`; `license = "MIT"` en `pyproject.toml`. Conservar las licencias de Encode Sans y HTMX.
- [ ] **Step 2:** README: qué hace y captura; instalación en macOS y Linux (Windows, marcado como no probado); primer arranque; tabla de opciones de IA con coste y destino de los datos; Ollama con `OLLAMA_CONTEXT_LENGTH=16384`; privacidad; límites (España/UE, fuentes sobre todo tech); arquitectura y decisiones técnicas; desarrollo. Actualizar el aviso sobre `agy` con las condiciones vigentes. En Docker, explicar que `127.0.0.1` no es el equipo anfitrión. Corregir la sección que afirma que el refresco es síncrono.
- [ ] **Step 3:** Revisar `docs/` en busca de datos personales. `git grep -n PolyForm` → sin resultados fuera del plan.
- [ ] **Step 4:** Commit `docs: publicar con licencia MIT`.

### Task 6: Prueba de cierre

- [ ] **Step 1:** Construir el wheel e instalarlo con `uv tool install` usando `HOME`, `UV_TOOL_DIR` y `UV_TOOL_BIN_DIR` temporales; arrancar `joboffers` desde otra carpeta y en otro puerto.
- [ ] **Step 2:** En el navegador: alta ficticia como Data Engineer en Bilbao, CV en PDF, IA compatible apuntando a un servidor falso local, prueba de conexión, oferta manual y puntuación. Comprobar que el servidor falso no recibe el nombre ni el email.
- [ ] **Step 3:** Reiniciar y comprobar que perfil, IA y nota siguen ahí. Comparar fecha y tamaño de `profile/` y `jobradar.db` del autor antes y después: sin cambios.
- [ ] **Step 4:** `uv run ruff check src tests` y `uv run pytest -q` → sin errores.
- [ ] **Step 5:** Guardar el diff y pasarlo a `audit`; al tocar claves y privacidad, segunda revisión con Opus. Corregir, repetir Step 4 y consultar al asesor.
- [ ] **Step 6:** Pedir permiso para push y PR.
