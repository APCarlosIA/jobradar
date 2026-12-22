# Job Radar

![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue)
[![CI](https://github.com/APCarlosIA/jobradar/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/APCarlosIA/jobradar/actions/workflows/ci.yml)

Aplicación web **100 % local** (`FastAPI + HTMX + SQLite WAL`, escuchando solo en `127.0.0.1`) que reúne ofertas de empleo desde **14 fuentes abiertas/ATS** (Greenhouse, Lever, Ashby, SmartRecruiters, Recruitee, Workable, Personio, Arbeitnow, RemoteOK, Remotive, Himalayas, We Work Remotely, Jobicy, Working Nomads, Hacker News Hiring, Adzuna, Jooble, InfoJobs, JSearch), alertas de LinkedIn por correo/archivo y entrada manual; las filtra por reglas de coste cero y las puntúa contra tu perfil técnico anonimizado mediante salidas estructuradas de LLM.

---

## Capturas (datos de demostración)

> Las capturas se han generado exclusivamente con [`fixtures/sample_jobs.json`](fixtures/sample_jobs.json) y un perfil ficticio.

### Dashboard de ofertas y filtros HTMX
![Dashboard de Job Radar con ofertas de ejemplo](docs/img/dashboard.png)

### Detalle de oferta, desglose de subpuntuaciones y generación de candidatura
![Detalle de oferta con subpuntuaciones, riesgos, gaps y generador de carta/CV](docs/img/job-detail.png)

---

## Arquitectura

```mermaid
flowchart LR
    S["14 fuentes abiertas / ATS<br/>+ Alertas LinkedIn (.eml/IMAP)<br/>+ URL manual"] --> I["Ingesta y deduplicación<br/>(pipeline.py + dedup.py)"]
    I --> DB[("SQLite WAL<br/>(jobradar.db)")]
    DB --> PF["Prefiltro por reglas<br/>(prefilter.py, coste 0)"]

    P["Perfil local (profile/)<br/>CV, LinkedIn, proyectos, preferences.yaml"] --> SAN["Sanitizer PII<br/>(sanitizer.py → profile_summary.json)"]

    PF --> SC["Scoring por lotes + caché score_hash<br/>(scorer.py → Gemini / Groq / Agy manual)"]
    SAN --> SC
    SC --> DB

    DB --> UI["UI Web local (FastAPI + HTMX)<br/>Dashboard (/), Detalle (/jobs/{id}), Gaps (/gaps)"]
    SAN --> GEN["Generación en Markdown<br/>(writer.py + projects.py)<br/>Carta, CV adaptado, plan de gaps y proyectos"]
    DB --> GEN
    GEN --> UI
```

---

## Arranque rápido (demo con fixtures en < 5 minutos)

Sin configurar API keys ni perfil personal, Job Radar inicializa automáticamente la base de datos SQLite y carga ofertas de ejemplo desde `fixtures/sample_jobs.json`.

### Opción 1: Sin Docker (Python 3.12+ y `uv`)

```bash
git clone https://github.com/APCarlosIA/jobradar.git
cd jobradar
./run.sh
# o, tras instalar el paquete en tu entorno:
joboffers
```

`run.sh` crea `.env` a partir de `.env.example` si no existe, sincroniza dependencias con `uv sync --python 3.12`, inicializa `jobradar.db` (SQLite WAL + migraciones ligeras) cargando `fixtures/sample_jobs.json` si está vacía, y abre `http://127.0.0.1:${PORT:-8000}`.

### Opción 2: Con Docker

```bash
docker build -t jobradar .
docker run --rm -p 127.0.0.1:8000:8000 \
  -v jobradar_data:/data \
  jobradar
```

Abre `http://127.0.0.1:8000`. La base de datos SQLite persiste en el volumen `/data` (`DATABASE_URL=sqlite:////data/jobradar.db`). Para usar tus claves o tu perfil local, pasa variables de entorno (p. ej. `--env-file .env`) y monta tu carpeta local en `/data/profile`:

```bash
docker run --rm -p 127.0.0.1:8000:8000 \
  --env-file .env \
  -v jobradar_data:/data \
  -v "$(pwd)/profile:/data/profile" \
  jobradar
```

> El contenedor corre con usuario no-root (`appuser`) y `.dockerignore` excluye `.env`, `profile/`, `inbox/` y `*.db` del contexto de build.

---

## Configuración de tu perfil (`profile/`, git-ignorado)

1. Coloca en `profile/`:
   - `cv.pdf` (o `cv.md`)
   - `linkedin.md` (texto copiado de tu perfil)
   - `projects.md` (descripción y enlaces de tus proyectos)
   - `preferences.yaml` (puedes copiar [`config/preferences.example.yaml`](config/preferences.example.yaml))
2. Genera y cachea el resumen anonimizado:

```bash
uv run python -m jobradar profile build
```

---

## Proveedores de IA (`LLMProvider`)

Configurables en `.env` (ver [`.env.example`](.env.example)) y seleccionables en la interfaz:

1. **Gemini API (`GeminiApiProvider`)**: usa `google-genai` con `GEMINI_API_KEY` (AI Studio, modelo por defecto `gemini-2.5-flash`), `response_schema`, `temperature=0`, rate limiting y backoff ante 429. Es el **único** proveedor permitido si activas `AUTO_REFRESH_ENABLED=true`.
2. **Agy CLI (`AgyCliProvider`)**: ejecuta el binario oficial `agy -p --output-format json` (modelo configurable con `AGY_MODEL`) como subproceso usando tu sesión propia de `agy`. **Solo se ejecuta por acción manual ("Puntuar ahora")**, limitado a **1 lote por pulsación**: sin bucles, sin reintentos agresivos, sin paralelismo y nunca en tareas programadas. Si detecta cuota agotada, se detiene y muestra cuándo se resetea.
3. **Groq (`GroqProvider`)**: respaldo opcional con `GROQ_API_KEY` (modelo por defecto `llama-3.3-70b-versatile`).

Si no hay API keys o se agota la cuota, las ofertas permanecen en estado `pending_score` sin perder datos.

---

## Flujo principal: Oferta → Gaps → Propuestas → Candidatura

- **Dashboard (`/`):** paginado con filtros HTMX (búsqueda, ubicación, fuente, modalidad, veredicto, estado kanban, score mínimo, antigüedad y ordenación por score/recientes/salario) y cambio rápido de estado kanban desde cada tarjeta.
- **Detalle (`/jobs/{id}`):** desglose de las 5 subpuntuaciones, razones, riesgos, skills faltantes y generación en Markdown (solo hechos reales del perfil, con botones **Copiar** y **Descargar `.md`**) de **carta de presentación**, **CV adaptado** y **plan rápido de cierre de gaps**.
- **Gaps y Proyectos (`/gaps`):** ranking normalizado de skills faltantes en ofertas top y generador de propuestas de proyectos personales para portfolio con seguimiento de estado.

---

## Privacidad, datos enviados y términos de uso

- **Servidor estrictamente local:** escucha solo en `127.0.0.1` (y en Docker se publica solo en `127.0.0.1:8000`). Incluye protección anti-CSRF por validación de `Origin`/`Referer`/`Sec-Fetch-Site`, `Content-Security-Policy` estricta (sin `'unsafe-inline'` ni `'unsafe-eval'`), `Permissions-Policy` y assets estáticos servidos 100 % en local (`src/jobradar/web/static/`). `.env`, `profile/`, `inbox/` y `*.db` están en `.gitignore` y `.dockerignore`.
- **Anonimización antes de enviar al modelo (`sanitizer.py`):** oculta por defecto nombre completo (con variantes con/sin tildes), email, teléfono, DNI/NIE, fecha de nacimiento, dirección exacta y URL personal de LinkedIn. Conserva ciudad/provincia, puesto y empresa actual y enlaces a tus repositorios de GitHub.
- **Datos enviados a Gemini (`GeminiApiProvider`):** se envía el resumen anonimizado de tu perfil junto con el título, empresa, ubicación y descripción de las ofertas a evaluar (o para generar carta/CV). En el Espacio Económico Europeo (EEE), Google aplica condiciones de tratamiento equivalentes a servicios de pago incluso en el nivel gratuito de la API de Gemini; **verifica siempre los términos vigentes de Google AI Studio** antes de enviar información sensible.
- **Riesgo de ToS con `agy` (`AgyCliProvider`):** usar tu suscripción de Google vía CLI está pensado exclusivamente para uso interactivo/manual puntual. Automatizarlo en cron o con bucles podría infringir los términos de servicio de tu cuenta de Google; por diseño, Job Radar bloquea `AgyCliProvider` en cualquier tarea programada.

---

## Alertas de LinkedIn (sin scraping)

Job Radar **no scrapea LinkedIn** (ni siquiera en la entrada manual por URL, donde `linkedin.com` está bloqueado explícitamente). Puedes ingerir alertas de dos formas:
- Exportando emails de alertas como `.eml` o `.html` dentro de `inbox/`.
- Configurando `IMAP_USER` e `IMAP_PASSWORD` (App Password) en `.env`. Si activas `IMAP_DELETE_PROCESSED=true`, los correos procesados se mueven de forma segura mediante `UID` a la carpeta `JobRadar/Processed` solo después de confirmar el guardado en SQLite.

---

## Cómo añadir una fuente o un proveedor nuevo

- **Nueva fuente:** crea un módulo en `src/jobradar/sources/` heredando de `JobSource` (`fetch() -> list[RawJob]`), respeta `robots.txt` (`is_allowed_by_robots`) y añádelo a `get_default_sources()` en `src/jobradar/ingestion/pipeline.py`.
- **Nuevo proveedor LLM:** crea una clase en `src/jobradar/scoring/providers/` heredando de `LLMProvider` (`score_batch` y `generate_text`) y regístrala en `get_provider()` en `src/jobradar/scoring/providers/__init__.py`.

---

## Limitaciones conocidas

- **Salarios estimados:** muchas ofertas públicas no incluyen banda salarial; en esos casos el LLM estima un rango marcado como `(Estimado)`, lo que introduce incertidumbre en el subscore salarial.
- **Refresco síncrono:** `POST /actions/refresh` consulta las fuentes secuencialmente en la misma petición HTTP (puede tardar 20–60 s dependiendo de las APIs externas).
- **Descripciones cortas en algunas fuentes:** conectores como SmartRecruiters o alertas de email devuelven resúmenes breves en el listado sin descargar la descripción completa.

El resto de mejoras planificadas está documentado en [`docs/backlog.md`](docs/backlog.md).

---

## Assets frontend offline (Tailwind CSS y HTMX)

La UI funciona **100 % sin conexión** y sin recursos de terceros:

- **Tailwind CSS (`src/jobradar/web/static/tailwind.css`):** compilado con Tailwind Standalone CLI `v3.4.17` (sin Node en el repo ni en Docker). Para regenerarlo tras añadir clases en las plantillas:
  ```bash
  # Descargar binario oficial para tu arquitectura y verificar SHA-256 contra sha256sums.txt de la release v3.4.17
  # macOS arm64 SHA-256: a1d0c7985759accca0bf12e51ac1dcbf0f6cf2fffb62e6e0f62d091c477a10a3
  tailwindcss -c tailwind.config.js -i src/jobradar/web/static/input.css -o src/jobradar/web/static/tailwind.css --minify
  ```
  Los colores, medidas y componentes se definen en `src/jobradar/web/static/input.css`; `tailwind.config.js` solo expone esos valores como clases.
- **Encode Sans (`src/jobradar/web/static/fonts/`):** fuente variable (peso y ancho) servida en local, con licencia SIL OFL 1.1 (`OFL.txt`).
- **HTMX (`src/jobradar/web/static/htmx.min.js`):** vendorizado en versión `2.0.4` (`SHA-256: e209dda5c8235479f3166defc7750e1dbcd5a5c1808b7792fc2e6733768fb447`). Para actualizarlo:
  ```bash
  curl -fsSL -o src/jobradar/web/static/htmx.min.js https://unpkg.com/htmx.org@<VERSION>/dist/htmx.min.js
  shasum -a 256 src/jobradar/web/static/htmx.min.js
  ```
  *(Actualiza el hash y la versión en esta sección tras verificarlo.)*

---

## Tests y linting

```bash
uv run ruff check src tests
uv run pytest -v
```

Todos los tests usan mocks y un `conftest.py` aislado en `tmp_path`: nunca leen `profile/` real ni hacen llamadas reales a LLMs o IMAP.

---

## Licencia

Este proyecto se distribuye bajo la licencia **[PolyForm Noncommercial License 1.0.0](LICENSE)** (`PolyForm-Noncommercial-1.0.0`):
- **Uso personal y no comercial:** permitido de forma gratuita.
- **Uso comercial:** no permitido sin autorización previa. Todos los derechos comerciales quedan reservados al autor (`APCarlosIA`).
