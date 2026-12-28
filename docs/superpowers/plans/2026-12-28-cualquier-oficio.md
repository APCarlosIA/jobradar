# Job Radar para cualquier oficio: plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Que una persona de cualquier oficio configure Job Radar desde la web y vea ofertas de su zona en España.

**Architecture:** Se amplía lo que ya existe: el guardado atómico del `.env` sirve para las claves de ofertas, dos fuentes nuevas leen datos públicos regionales, y el resto son cambios en prefiltro, plantillas y prompts.

**Tech Stack:** Python, FastAPI, Jinja2, HTMX, SQLAlchemy + SQLite, httpx, pytest. Sin dependencias nuevas.

**Spec:** `docs/superpowers/specs/2026-12-28-profesiones-no-tech-design.md`

## Global Constraints

- Rama `feat/cualquier-oficio` desde `main`. El primer commit añade el diseño y este plan. No hacer `push` sin permiso.
- Rutas de código relativas a `src/jobradar/`; pruebas en `tests/`. Ejecutar: `.venv/bin/python -m pytest -q`.
- Las pruebas no tocan la red ni el `.env` o el perfil reales (`tests/conftest.py`).
- Antes de cada commit pasa la suite completa; actualizar las pruebas antiguas que comprueben textos o filtros cambiados.
- Sin dependencias nuevas. Textos visibles en español, con el estilo de las plantillas actuales.
- Las claves nunca se vuelven a mostrar, ni aparecen en errores o registros.
- No se cambia `PROMPT_VERSION` ni las claves internas de puntuación (`encaje_tecnico`, `codigo_agentes`, `want_more`).
- No se extraen páginas web de Adzuna, Jooble o LinkedIn. No se esquiva la protección contra robots.

## Review Focus

1. La clave de Adzuna va en la URL: no debe salir en errores ni en el registro de `httpx` (Tarea 1).
2. Una fuente regional devuelve HTML o una redirección en vez de datos: falla ella sola y lo dice (Tarea 7).
3. Una oferta presencial de otra provincia no debe pasar el filtro solo por llevar «España» (Tarea 7).
4. Guardar con la casilla de la clave en blanco conserva la clave anterior (Tarea 1).
5. La IA no devuelve «de qué va», o devuelve un texto enorme: la nota se guarda igual (Tarea 10).

---

### Task 1: Clave de Adzuna desde la web

**Files:** Modify `web/ai_settings.py`, `web/routes.py`, `web/templates/ai.html`, `web/templates/base.html`; Test `tests/test_web.py`

**Interfaces:**
- Produces: `SOURCE_VARS: frozenset[str]` = `ADZUNA_APP_ID`, `ADZUNA_APP_KEY`; `save_source_keys(values: dict[str, str], env_file: Path) -> None`; `check_adzuna(app_id: str, app_key: str) -> None` (lanza `ProviderError`).

- [ ] **Step 1: Pruebas que fallan**

```python
def test_save_adzuna_keys_and_keep_blank(tmp_path):
    env = tmp_path / ".env"
    save_source_keys({"ADZUNA_APP_ID": "abc", "ADZUNA_APP_KEY": "secreto123"}, env)
    save_source_keys({"ADZUNA_APP_ID": "abc"}, env)
    assert dotenv_values(env)["ADZUNA_APP_KEY"] == "secreto123"
    with pytest.raises(ProviderError):
        save_source_keys({"AGY_BIN": "x"}, env)

def test_check_adzuna_never_leaks_key(monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    # httpx.get sustituido por uno que devuelve 401 con la URL completa
    with pytest.raises(ProviderError) as exc:
        check_adzuna("abc", "secreto123")
    assert "secreto123" not in str(exc.value) + caplog.text

def test_connections_page(client):
    page = client.get("/ai").text
    assert "Ofertas: Adzuna" in page and "Conexiones" in page
```

Añadir además un caso con `httpx.MockTransport` que compruebe que, tras importar `jobradar.config`, el registro no contiene la clave: se consigue con `logging.getLogger("httpx").setLevel(logging.WARNING)` en `config.py`.

- [ ] **Step 2:** `.venv/bin/python -m pytest tests/test_web.py -q` → FAIL.
- [ ] **Step 3: Implementar.** `save_ai_settings` y `save_source_keys` comparten el mismo cuerpo atómico (extraerlo); cada una valida contra su conjunto de variables. `hidden_by_system()` mira también `SOURCE_VARS`, y `tests/conftest.py` limpia esas variables. Rutas `POST /sources` y `POST /sources/test`, como `/ai` y `/ai/test`. `/ai` pasa a titularse «Conexiones» (menú, `<title>`, mensajes que dicen «/ai» o «IA»); la URL no cambia. Guía en el bloque: crear cuenta en `https://developer.adzuna.com/`, copiar ID y clave, pegar, probar; decir que las condiciones permiten la búsqueda personal y mencionan una evaluación de 14 días, con enlace a `https://developer.adzuna.com/docs/terms_of_service`.
- [ ] **Step 4:** Pruebas → PASS.
- [ ] **Step 5:** Commit `feat: poner la clave de Adzuna desde la web`.

### Task 2: Explicar una lista vacía

**Files:** Modify `web/routes.py`, `web/templates/partials/job_list.html`; Test `tests/test_web.py`

**Interfaces:** Produces `explain_empty_list(db: Session, prefs: Preferences) -> list[tuple[str, str]]` (mensaje, enlace).

- [ ] **Step 1: Pruebas que fallan:** `test_empty_reason_missing_key` (sin claves → un mensaje que contiene «Adzuna», enlace `/ai`); `test_empty_reason_no_city` (`remote_min_preference="hybrid"`, `allowed_cities=[]` → «ciudad», `/profile`); `test_empty_reason_discarded` (3 ofertas `filtered_out` con el mismo `prefilter_reason` → contiene «3» y el motivo).
- [ ] **Step 2:** Ejecutar → FAIL.
- [ ] **Step 3: Implementar.** Motivos: los 3 `prefilter_reason` más repetidos, agrupando por el texto anterior a `:`. Se muestra solo cuando `ns.filtered` es falso, debajo del mensaje actual.
- [ ] **Step 4:** PASS. **Step 5:** Commit `feat: explicar por qué la lista está vacía`.

### Task 3: Fuentes remotas sin el límite de programación

**Files:** Modify `sources/weworkremotely.py`, `sources/workingnomads.py`; Test `tests/test_sources.py`

- [ ] **Step 1: Pruebas que fallan:** `test_wwr_reads_both_feeds` (feeds distintos con un enlace repetido → sin duplicados y con la oferta del feed general); `test_workingnomads_keeps_any_category` (una oferta `category_name="Healthcare"` aparece).
- [ ] **Step 2:** FAIL.
- [ ] **Step 3: Implementar.** WWR lee `https://weworkremotely.com/remote-jobs.rss` además de la URL actual, 60 entradas de cada una; comprobar esa URL con una petición real antes de fijarla. Si un feed falla, se conservan los otros y queda en `last_errors`. Working Nomads: borrar `TECH_CATEGORIES` y su filtro; el tope de 120 se queda.
- [ ] **Step 4:** PASS. **Step 5:** Commit `feat: traer ofertas remotas de cualquier oficio`.

### Task 4: Textos neutros y carencias

**Files:** Modify `web/routes.py` (`_CRITERIA`), `web/templates/profile.html`, `dashboard.html`, `gaps.html`, `generation/projects.py`; Test `tests/test_web.py`, `tests/test_project_proposals.py`

- [ ] **Step 1: Pruebas que fallan:** `/profile` contiene «Encaje con tu experiencia», «Empresa y futuro», «Tareas o herramientas que quieres hacer más», «Proyectos, prácticas y formación» y no contiene «tecnologías detectadas»; `/` contiene «Puesto, empresa o palabra clave»; `/gaps` contiene «Pide propuestas», «3 propuestas», «Herramientas:». La instrucción de `build_project_proposals_messages` contiene «curso», «certificación», «práctica» y «No inventes».
- [ ] **Step 2:** FAIL.
- [ ] **Step 3: Implementar** según la tabla del apartado 4 del diseño. La instrucción de propuestas pide actividades del oficio (proyecto, curso, certificación o práctica); prohíbe inventar nombres de cursos, enlaces o requisitos de titulación, y si algo exige titulación lo dice y pide comprobarlo. Mismo formato JSON.
- [ ] **Step 4:** PASS. **Step 5:** Commit `feat: textos válidos para cualquier oficio`.

### Task 5: Condiciones de Adzuna

**Files:** Modify `sources/adzuna.py`, `web/templates/partials/macros.html`, `partials/job_list.html`, `job_detail.html`, `notifications.py`, `analytics.py`; Test `tests/test_sources.py`, `tests/test_web.py`, `tests/test_notifications.py`, `tests/test_market.py`

- [ ] **Step 1: Pruebas que fallan:** con `salary_is_predicted="1"` la oferta sale sin salario y con `"0"` lo conserva (el campo llega como texto); lista y ficha de una oferta Adzuna contienen un enlace a `https://www.adzuna.es` con el texto `Adzuna`; `format_digest_message` incluye «Adzuna» y ese enlace; la ficha contiene «comprueba que sigue abierta»; el Markdown de mercado contiene «licencia de Adzuna» cuando hay ofertas suyas.
- [ ] **Step 2:** FAIL.
- [ ] **Step 3: Implementar.** Etiqueta de al menos 116×23 px (`min-width`/`min-height` en una clase; en `web/static/input.css`; regenerar `tailwind.css` con el comando de `CONTRIBUTING.md`, Tailwind 3.4.17). Sin cargar nada externo.
- [ ] **Step 4:** PASS. **Step 5:** Commit `fix: cumplir las condiciones de Adzuna al mostrar ofertas`.

### Task 6: Provincias y clave propia de oferta

**Files:** Create `profile/regions.py`; Modify `scoring/prefilter.py`, `sources/base.py`, `ingestion/dedup.py`; Test `tests/test_prefilter.py`, `tests/test_dedup.py`

**Interfaces:** Produces
- `REGION_PROVINCES: dict[str, tuple[tuple[str, ...], ...]]` con claves `"cyl"` (Ávila, Burgos, León, Palencia, Salamanca, Segovia, Soria, Valladolid, Zamora), `"cataluna"` (Barcelona, Girona/Gerona, Lleida/Lérida, Tarragona).
- `city_aliases(city: str) -> tuple[str, ...]`; `regions_for(cities: list[str]) -> set[str]` (sin distinguir mayúsculas ni tildes, por nombre exacto).
- `RawJob.dedup_key: str | None = None`; `ingest_jobs` lo usa si viene.

- [ ] **Step 1: Pruebas que fallan:** `regions_for(["gerona"]) == {"cataluna"}`; `regions_for(["Palamós"]) == set()`; una oferta `onsite` en «Palamós, Girona, España» pasa con `allowed_cities=["Gerona"]`; dos `RawJob` con igual empresa, título y lugar pero distinto `dedup_key` insertan 2.
- [ ] **Step 2:** FAIL. **Step 3:** Implementar; `_location_allowed` compara contra los alias de cada ciudad.
- [ ] **Step 4:** PASS. **Step 5:** Commit `feat: reconocer provincias y ofertas sin empresa`.

### Task 7: Fuentes regionales

**Files:** Create `sources/regional.py`; Modify `ingestion/pipeline.py` (`get_default_sources`), `fixtures_loader.py` (`source_label`), `web/templates/job_detail.html`, `profile.html`, `web/routes.py`; Test `tests/test_sources.py`, `tests/test_web.py`

**Interfaces:**
- Consumes: `city_aliases`, `regions_for`, `RawJob.dedup_key`, `matches_target_role`.
- Produces: `CastillaLeonSource` (`name="ecyl"`), `CataluniaSource` (`"feinaactiva"`). Murcia queda fuera: redirige al `USER_AGENT` de la app a una protección contra robots.

Datos comunes: sin puestos o sin provincia de esa región en `allowed_cities`, `fetch()` devuelve `[]` sin pedir nada. Solo devuelve ofertas de los últimos `max_age_days` (30 si no hay), cuyo título case con un puesto (`role_alternatives`) y cuya provincia o municipio case con una ubicación. `location` = «municipio, provincia, España». `remote_type` = `infer_remote_type(...)`, y `"onsite"` si sale `unknown`. `dedup_key` = `f"{name}|{id}"`. Empresa ausente = «No indicada». No se guarda salario.

| Fuente | URL | id, título, fecha, texto, enlace |
|---|---|---|
| Castilla y León | `https://analisis.datosabiertos.jcyl.es/api/explore/v2.1/catalog/datasets/ofertas-de-empleo/records` | `identificador`, `titulo`, `fecha_publicacion` (ISO), `descripcion`, `enlace_al_contenido`; lugar: `localidad_asset0`, `provincia` |
| Cataluña | `https://feinaactiva.gencat.cat/api/offers/offers-xml` (`<ad>`) | `id`, `title`, `date` (dd/mm/aaaa), `content`, `url`; lugar: `city`, `region`; `company`; solo `status=PUBLISHED` |

Castilla y León pide, por cada puesto (máximo 5), `where=search(titulo,"<puesto>") and fecha_publicacion>="<AAAA-MM-DD>"` y `limit=100`; quitar comillas y barras invertidas del puesto. Cataluña descarga el listado (7 MB, `timeout=60`), filtra y lo descarta. El XML se rechaza si contiene `<!DOCTYPE`.

- [ ] **Step 1: Pruebas que fallan**, con respuestas de ejemplo:
  - por fuente: entra la oferta que casa y quedan fuera la de otro puesto, la antigua y la de otra provincia;
  - sin provincia de la región, `httpx.get` no se llama;
  - una fuente que responde 302 o HTML: `fetch()` lanza y `run_ingestion` marca solo esa en error;
  - `evaluate_prefilter` rechaza una oferta regional de León para `allowed_cities=["Madrid"]`;
  - la ficha muestra la fuente, «Oferta del dd/mm/aaaa, consultada el dd/mm/aaaa» y el enlace; el perfil con «Girona» sugiere «Administratiu».
- [ ] **Step 2:** FAIL.
- [ ] **Step 3: Implementar.** Atribución: «Junta de Castilla y León (CC BY 4.0)», «Generalitat de Catalunya, Feina Activa (licencia abierta de información)». Avisos del perfil: «Para ver las ofertas públicas de Castilla y León o Cataluña, añade el nombre de la provincia.» y, con una provincia catalana, «Muchas ofertas de Cataluña están en catalán: añade el puesto también en catalán (por ejemplo, «Administratiu»).».
- [ ] **Step 4:** PASS, y una consulta real a cada fuente con un perfil ficticio; anotar las cifras.
- [ ] **Step 5:** Commit `feat: ofertas públicas de Castilla y León y Cataluña`.

### Task 8: Texto completo de SmartRecruiters

**Files:** Create `ingestion/enrich.py`; Modify `ingestion/pipeline.py`; Test `tests/test_sources.py`

**Interfaces:** Produces `enrich_descriptions(db: Session, prefs: Preferences, limit: int = 40) -> int`, llamada al final de `run_ingestion`.

- [ ] **Step 1: Prueba que falla:** de dos ofertas `smartrecruiters:X` con descripción corta, solo se pide el detalle de la que pasa `evaluate_prefilter`; queda con el texto de `jobDescription` y `qualifications`; un 404 la deja como estaba.
- [ ] **Step 2:** FAIL. **Step 3:** Implementar con `https://api.smartrecruiters.com/v1/companies/{slug}/postings/{external_id}`, uniendo `jobAd.sections.*.text` con `clean_html`; candidatas: descripción de menos de 200 caracteres y `scoring_status` `pending_prefilter` o `pending_score`; añadir una prueba de que una `scored` no se toca. Usar `RateLimiter`. Un fallo aquí no rompe `run_ingestion`.
- [ ] **Step 4:** PASS. **Step 5:** Commit `feat: guardar el texto de las ofertas de SmartRecruiters`.

### Task 9: Pegar el texto de una oferta

**Files:** Modify `web/routes.py`, `web/templates/job_detail.html`; Test `tests/test_web.py`

**Interfaces:** Produces `POST /jobs/{job_id}/description` (campo `description`).

- [ ] **Step 1: Pruebas que fallan:** en una oferta `adzuna` guarda el texto y pone `scoring_status="pending_score"`; texto vacío o de más de 20.000 caracteres no cambia nada; en una oferta de otra fuente responde 400; con descripción de menos de 600 la ficha de `adzuna`, `jooble` o `linkedin_email` muestra «Nota con poca información: abre la oferta original».
- [ ] **Step 2:** FAIL. **Step 3:** Implementar; formulario en la ficha solo para esas tres fuentes, y no en ofertas `filtered_out` (no saltarse el filtro).
- [ ] **Step 4:** PASS. **Step 5:** Commit `feat: pegar el texto completo de una oferta`.

### Task 10: «De qué va el puesto»

**Files:** Modify `models.py`, `db.py`, `scoring/prompts.py`, `scoring/scorer.py`, `web/templates/job_detail.html`; Test `tests/test_scoring_schema.py`, `tests/test_web.py`

**Interfaces:** Produces `JobScoreOutput.de_que_va: str | None = None` (recortado a 600 caracteres); columna `Job.role_summary` (`TEXT`), añadida a `_JOBS_MIGRATION_COLUMNS`.

- [ ] **Step 1: Pruebas que fallan:** una respuesta sin `de_que_va` valida; una de 5.000 caracteres se recorta a 600; la migración añade la columna a una base antigua; la ficha muestra «De qué va el puesto» solo si hay texto.
- [ ] **Step 2:** FAIL. **Step 3:** Implementar; en el JSON de la instrucción: `"de_que_va": "2 o 3 frases sobre lo que hará quien ocupe el puesto, solo con lo que dice la oferta"`. No tocar `PROMPT_VERSION`. Revisar el límite de tokens de salida de cada proveedor y ajustar el tamaño de lote solo si una respuesta real se corta.
- [ ] **Step 4:** PASS. **Step 5:** Commit `feat: resumir de qué va cada puesto`.

### Task 11: Guías de Jooble, InfoJobs y JSearch

**Files:** Modify `web/ai_settings.py` (`SOURCE_VARS`), `web/routes.py`, `web/templates/ai.html`, `README.md`, `README.en.md`, `.env.example`; Test `tests/test_web.py`

- [ ] **Step 1: Comprobar antes de escribir:** en `https://developer.infojobs.net/` si se puede registrar una aplicación; en RapidAPI y `https://app.openwebninja.com` qué clave acepta `jsearch.p.rapidapi.com` (lo que usa `sources/jsearch.py`). No crear cuentas: lo que exija una, se anota como «sin comprobar» en la guía.
- [ ] **Step 2: Prueba que falla:** `save_source_keys` acepta `JOOBLE_API_KEY`, `INFOJOBS_CLIENT_ID`, `INFOJOBS_CLIENT_SECRET` y `RAPIDAPI_KEY`, y `/ai` contiene una guía por cada una sin mostrar valores guardados.
- [ ] **Step 3: Implementar.** Cada guía: dónde registrarse, qué copiar, límites y condiciones comprobados. Jooble: formulario en `https://jooble.org/api/about` (nombre, cargo, correo, web y teléfono); condiciones en `https://jooble.org/info/terms`. InfoJobs: entrar con la cuenta de InfoJobs y registrar la aplicación; se obtienen Client ID y Client secret; la app no ha comprobado sus condiciones.
- [ ] **Step 4:** PASS. **Step 5:** Commit `docs: guías para las claves de Jooble, InfoJobs y JSearch`.

### Task 12: Documentación y recorrido real

**Files:** Modify `README.md`, `README.en.md`, las dos capturas

- [ ] **Step 1:** `.venv/bin/python -m pytest -q` → todo pasa.
- [ ] **Step 2:** Con `JOBOFFERS_HOME` en una carpeta vacía y un perfil ficticio de administrativo con ubicación Valladolid: configurar desde la web, buscar, puntuar, abrir una ficha y Carencias. Anotar cuántas ofertas salen por fuente. Puntuar una de un municipio que no sea capital: si la IA la descarta por ubicación, escribir en el prompt «<provincia> (toda la provincia)» solo para las de la tabla.
- [ ] **Step 3:** Actualizar los dos README (fuentes regionales, Conexiones, límites) y repetir las capturas con datos ficticios.
- [ ] **Step 4:** Commit `docs: Job Radar para cualquier oficio`.
- [ ] **Step 5:** Guardar `git diff main` en un fichero y pasarlo a `audit`; hay claves de por medio, así que revisa además Opus. Corregir antes de proponer subirlo.
