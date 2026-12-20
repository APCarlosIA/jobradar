# Backlog Priorizado — Job Radar

Mejoras de medio plazo, ideas grandes y hallazgos menores detectados durante las auditorías técnicas internas que quedan pendientes para futuras iteraciones. Priorizadas por impacto en conseguir un mejor empleo como AI Engineer.

---

## Prioridad Alta (Medio plazo, 1-2 días)

1. **Calibración del scoring con feedback real (Human-in-the-Loop)**
   - **Problema:** el scoring LLM tiende a ser optimista (en la DB inicial, 24 de 65 ofertas salen `aplicar` con media 82,6).
   - **Propuesta:** guardar un motivo breve cuando el usuario marca `descartada` o `aplicada`/`entrevista` e inyectar los últimos 5–10 ejemplos reales (positivos y negativos) como calibración *few-shot* en `prompts.py`.
   - **Esfuerzo:** M.

2. **Seguimiento real de candidaturas (CRM ligero)**
   - **Problema:** `Job` solo guarda `kanban_status` y `notes`, sin fechas de transición ni recordatorios.
   - **Propuesta:** añadir `applied_at`, `interview_at`, `next_followup_at` y `contact_info` en `Job` (con migración aditiva en `db.py`) y una pestaña/filtro "En proceso" que resalte candidaturas sin respuesta tras 7 días.
   - **Esfuerzo:** M.

3. **Verificación anti-alucinación en carta de presentación y CV adaptado**
   - **Problema:** `writer.py` prohíbe inventar experiencia vía prompt, pero no existe comprobación automática posterior.
   - **Propuesta:** tras generar un borrador, comparar entidades/tecnologías mencionadas frente a `ProfileSummary` y resaltar en la UI cualquier skill de la oferta que aparezca en el borrador pero no en el perfil real.
   - **Esfuerzo:** M.

4. **Ajuste del peso del salario estimado + curación de `companies.yaml`**
   - **Problema:** ~92 % de las ofertas puntuadas dependen de salario estimado por el LLM, y ese subscore pesa el 25 % del total; además, las 14 fuentes genéricas tienen un 98 % de ruido.
   - **Propuesta:** reducir la influencia del subscore salarial cuando `salary_is_estimated=True` (o mostrar banda de confianza), y ampliar `config/companies.yaml` con 30–50 empresas de producto IA en España/UE remoto en lugar de añadir más agregadores globales.
   - **Esfuerzo:** S–M.

5. **Activar alertas reales de LinkedIn (IMAP / `inbox/`)**
   - **Problema:** actualmente hay 0 ofertas de `linkedin_email` en la DB local.
   - **Propuesta:** configurar alertas filtradas en LinkedIn + App Password en `.env` (con el movimiento seguro a `JobRadar/Processed` ya implementado en T7) y añadir un fixture de email real anonimizado para tests de regresión del parser HTML.
   - **Esfuerzo:** S.

---

## Prioridad Media (Ideas grandes / Robustez)

6. **Detección y expiración de ofertas cerradas en ATS**
   - Marcar como `expired` las ofertas de ATS que desaparecen del board durante 2 ejecuciones consecutivas para no invertir tiempo en vacantes cerradas.
   - **Esfuerzo:** M.

7. **Enriquecimiento selectivo de descripciones cortas (SmartRecruiters, LinkedIn Email, Jooble)**
   - En `SmartRecruiters` (`ats.py:166-204`), el listado solo devuelve `department | function | experienceLevel` sin cuerpo; añadir descarga del detalle solo para títulos que pasen el filtro técnico, o botón "Completar descripción" bajo demanda en `/jobs/{id}`.
   - **Esfuerzo:** M.

8. **Alertas locales / digest de ofertas top**
   - Cuando `AUTO_REFRESH_ENABLED=true` (con Gemini API), lanzar notificación local en macOS (`osascript`) solo cuando aparezca una oferta nueva con `score >= 80` y `veredicto == aplicar`.
   - **Esfuerzo:** S.

9. **Modo 100 % offline para la UI (empaquetar Tailwind y HTMX en `static/`)**
   - Actualmente `base.html` carga Tailwind CDN y HTMX desde `unpkg.com`. Servir los assets localmente desde `src/jobradar/web/static/` garantiza funcionamiento sin internet.
   - **Esfuerzo:** S.

---

## Hallazgos técnicos pendientes (severidad Media/Baja)

- **`A-08` (Medio):** añadir `threading.Lock` no bloqueante en `/actions/refresh` y `/actions/score` para evitar solapamiento con `APScheduler` o doble clic, y mover refrescos largos a segundo plano con progreso HTMX.
- **`A-09` (Medio):** enriquecer ofertas duplicadas en `ingest_jobs()` cuando llegue una descripción más larga o salario real.
- **`A-10` (Medio):** añadir TTL (p. ej. 24 h) a `_ROBOTS_CACHE` y documentar explícitamente qué fuentes son APIs públicas exentas de `robots.txt`.
- **`A-12` (Medio):** añadir `temperature=0.0` + rate limit/backoff en `GroqProvider` y delimitación anti-prompt-injection explícita en los prompts.
- **`A-13` (Medio):** estandarizar un `TypeDecorator` UTC uniforme para evitar comparaciones naive vs aware en `DateTime(timezone=True)`.
- **`A-14`..`A-20` (Bajo):** `@lru_cache` en `get_settings()`, `clip_job_description()` en `writer.py`, validación elemento a elemento en `projects.py`, índices en `posted_at`/`fetched_at`/`verdict`, PRG en error de `/gaps/projects/generate` y completar tests unitarios de fuentes restantes.
