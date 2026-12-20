# Brief — Job Radar

## 1. Contexto y rol
- **Usuario:** Candidato junior en España (Valencia / remoto UE). Ingeniero informático. AI Engineer junior en consultora tecnológica (Azure, Power Platform, Copilot Studio; sobre todo low-code). Proyectos personales con código: agentes en Python, MCP con Groq, n8n, RAG. Objetivo: crecer hacia código, agentes, fine-tuning e inferencia (no investigación pura).
- **Proyecto:** "Job Radar", web LOCAL (solo en máquina local, sin despliegue) que reúne ofertas de empleo de varias fuentes y las puntúa contra el perfil (CV, LinkedIn, proyectos personales y preferencias) para encontrar un trabajo claramente mejor que el actual.
- **Qué es "mejor":** más salario, más trabajo con código y agentes, más remoto/flexibilidad y más crecimiento (empresa de producto tipo Bending Spoons frente a consultoría).
- **Puestos objetivo:** AI Engineer, Applied AI/LLM Engineer, agentes de IA, consultoría de IA, Power Platform/Copilot Studio/n8n con foco en agentes.
- **Ubicación:** Valencia presencial/híbrido, remoto en España o remoto en la UE.

## 2. Stack propuesto
- Python 3.12, FastAPI, SQLite (SQLAlchemy), HTMX + Jinja2 + Tailwind sin build de Node, APScheduler, `uv`.
- Arranque con `./run.sh` (instala dependencias, inicializa DB y abre `http://127.0.0.1:8000`).

## 3. Perfil (`profile/`, git-ignorado)
- `cv.pdf` o `.md` (extracción con `pypdf`), `linkedin.md`, `projects.md`, `preferences.yaml` (puestos, ubicaciones, salario actual y mínimo objetivo, pesos de criterios, empresas favoritas/lista negra, dealbreakers).
- Comando para generar `profile_summary.json` estructurado y cacheado.
- Opción para ocultar nombre, email, teléfono y dirección antes de enviar nada a un modelo.

## 4. Fuentes de ofertas (plugins `fetch() -> list[Job]`)
- APIs/RSS abiertas: Adzuna (ES), RemoteOK, Himalayas, Remotive, We Work Remotely.
- Portales de carreras Greenhouse/Lever/Ashby para una lista de empresas en YAML.
- Alertas de empleo de LinkedIn leídas por IMAP (app password en `.env`) o desde `.eml` en `inbox/`. Prohibido scrapear LinkedIn.
- Entrada manual por URL o texto.
- Respetar `robots.txt`, rate limits y términos de cada fuente. Si una fuente falla, las demás siguen.
- Deduplicación por URL canónica y por `(empresa, título normalizado, ubicación)`.

## 5. Puntuación con IA
- Prefiltro por reglas (ubicación, palabras clave, lista negra) antes de gastar cuota.
- Puntuación por lotes (20-30 ofertas por prompt) con array JSON validado por esquema: `score_total` (0-100), subpuntuaciones (encaje técnico, código/agentes, salario vs actual, remoto, crecimiento), `razones` (máx. 3), `riesgos`, `skills_que_faltan`, `veredicto` (`aplicar`/`guardar`/`descartar`) y frase de "por qué es mejor o peor que mi puesto actual".
- Pesos configurables en `preferences.yaml` (por defecto: salario 30, código/agentes 30, remoto 20, crecimiento 20).
- Salario no indicado = estimado y marcado como tal, nunca como dato.
- Caché por hash oferta+perfil.

## 6. Proveedor de IA intercambiable (`LLMProvider`)
1. `AgyCliProvider`: ejecuta `agy -p --output-format json` como subproceso con el login propio de `agy`. Nunca lee/guarda/reenvía tokens OAuth ni llama a endpoints de Antigravity directamente. Solo acción manual ("Puntuar ahora"): sin bucles, sin reintentos agresivos, sin tareas programadas, sin paralelismo. Detecta cuota agotada, se detiene y muestra cuándo se resetea.
2. `GeminiApiProvider`: SDK `google-genai`, API key gratuita de AI Studio en `.env`, modelo configurable, structured output, cola con rate limiting y backoff. Único usado por el refresco programado.
3. `GroqProvider`: respaldo opcional.
- Degradación elegante: si no hay cuota, las ofertas quedan como "pendientes de puntuar". UI muestra qué proveedor puntuó cada oferta y el consumo.

## 7. Interfaz web
- Dashboard ordenado por score con filtros (fuente, ubicación, remoto, score mínimo, estado) y búsqueda.
- Detalle con desglose, razones, riesgos y skills que faltan.
- Estados kanban (`nueva` → `interesante` → `aplicada` → `entrevista` → `descartada`) con notas.
- Generación de borrador de carta de presentación y CV adaptado (solo hechos reales del perfil).
- Vista "Gaps" con skills que más faltan en ofertas top.
- Refresco manual y programado cada 6 h con indicador de última ejecución y errores por fuente.
- Diseño sobrio, legible, modo oscuro.

## 8. Privacidad, seguridad y calidad
- Servidor solo en `127.0.0.1`. `.env`, `profile/`, `inbox/` y DB en `.gitignore`. `.env.example`.
- README en español con datos enviados a Gemini, términos del nivel gratuito (EEE) y riesgo de ToS de `agy`.
- Commits con email noreply de GitHub (usuario `APCarlosIA`).
- TDD con `pytest`, datos de ejemplo (fixtures) para arrancar sin API keys.
