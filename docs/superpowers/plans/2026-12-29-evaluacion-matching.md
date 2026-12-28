# Evaluación del matching: plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Entregar una línea base reproducible del prefiltro, la puntuación y el orden de ofertas para tres perfiles y dos longitudes de descripción.

**Architecture:** Añadir un banco sintético y un evaluador que aplica las reglas de producción antes de reutilizar el evaluador de puntuación. Un comando específico, `eval-matching`, genera un informe determinista y preserva la interfaz de `eval`.

**Tech Stack:** Python 3.12, Pydantic, JSON, argparse, Markdown, pytest y Ruff.

**Spec:** [Evaluación del matching para distintos oficios](../specs/2026-12-29-evaluacion-matching-design.md).

## Global Constraints

- Solo datos sintéticos, ejecución local sin red ni credenciales, Python 3.12 y sin dependencias nuevas.
- Se conserva el comportamiento del prefiltro, la rúbrica, los prompts y la puntuación de producción.
- Las comprobaciones autenticadas de Adzuna e InfoJobs siguen pendientes por separado.
- Empezar únicamente con autorización de implementación. Crear un worktree de Orca para el plan y usar su `progress.md` de Superpowers. Un escritor por worktree. Revisión independiente de cada tarea y del diff final mediante el control local de Orca. Sin push ni merge.

## Review Focus

1. Identidad de cada par y equivalencia de los metadatos. Cubierto en `test_matching_suite_rejects_invalid_pair`, tarea 1.
2. Etiquetas independientes de lo que devuelve el modelo y coherentes con el texto visible. Cubierto en `test_matching_suite_has_required_scenarios`, tarea 1, y en revisión manual.
3. Las respuestas ausentes permanecen sin nota y no alteran el orden. Cubierto en `test_matching_excludes_unscored_from_order`, tarea 2.
4. Los grupos sin denominador se distinguen de los grupos con cero errores. Cubierto en `test_matching_reports_empty_groups`, tarea 2.
5. El nuevo comando usa solo el banco sintético, genera resultados deterministas y conserva el comando histórico. Cubierto en `test_cli_eval_matching_is_offline_and_reproducible` y la prueba existente de `eval`, tarea 3.

## Mapa de cambios

| Ruta | Responsabilidad |
|---|---|
| `src/jobradar/evals/matching_dataset.json` | Banco sintético empaquetado. |
| `src/jobradar/evals/matching.py` | Validación del banco, coordinación del prefiltro y puntuación, agregación y Markdown. |
| `tests/test_matching_eval.py` | Contratos de datos, medición y CLI. |
| `src/jobradar/__main__.py` | Entrada de solo lectura `eval-matching`. |
| `README.md`, `README.en.md` | Uso y alcance de la nueva línea base. |

### Task 1: Banco versionado y etiquetas

**Archivos:** crear `matching.py`, `matching_dataset.json` y `tests/test_matching_eval.py` en las rutas del mapa.

**Interfaces:** `load_matching_suite(path: Path | None = None) -> MatchingSuite`. El banco se identifica como `matching-es-v1`. Contiene `reference_date` (2026-12-29) y perfiles `administracion`, `logistica` y `software`. Cada perfil contiene `ProfileSummary`, `Preferences` y cuatro ofertas base. Cada oferta conserva metadatos comunes y dos variantes. Una variante tiene ID entero único, texto visible, `expected_prefilter_pass`, `expected_verdicts` y justificación. La oferta base tiene ID de par, `scenario` (que identifica cuál de las cuatro situaciones de la especificación cubre) y `qualified_on_full_text`.

- [ ] Escribir `test_matching_suite_has_required_scenarios`. Afirmar 3 perfiles, 4 pares por perfil, 24 casos, IDs únicos, los cuatro valores de `scenario` por perfil y etiquetas no vacías. Comprobar que cada perfil incluye al menos una oferta apta cuyo título equivalente no coincide literalmente con `target_roles`, que el escenario de requisito excluyente pasa el prefiltro en ambas versiones (no usa `dealbreakers`), y que en los casos de prudencia el extracto no admite `aplicar`.
- [ ] Escribir `test_matching_suite_rejects_invalid_pair`. Rechazar un ID repetido, un extracto que supere 500 caracteres o no figure en el texto completo y un perfil con menos de cuatro pares. Guardar metadatos una sola vez por par para que las variantes los compartan.
- [ ] Ejecutar `uv run pytest -q tests/test_matching_eval.py`. Verificar RED por falta del cargador.
- [ ] Implementar el cargador y redactar los 24 casos. Usar `max_age_days=None` en los perfiles sintéticos para aislar puesto, ubicación y evidencia del texto del reloj del equipo. Incluir en cada perfil al menos una oferta apta con título equivalente distinto de los literales en `target_roles`, y redactar el requisito excluyente de la cuarta oferta fuera de `dealbreakers`, visible en el texto completo y ausente en el extracto. Conservar la fecha de referencia en el banco e informe. Revisar a mano cada etiqueta antes de ejecutar el evaluador.
- [ ] Ejecutar las pruebas nuevas y `uv run ruff check src tests`. Revisar y crear commit local de la tarea según el control del proyecto.

### Task 2: Medición por etapa y comparación por pares

**Archivos:** modificar `matching.py` y `tests/test_matching_eval.py`.

**Interfaces:** `run_matching_evaluation(suite: MatchingSuite, provider: LLMProvider) -> MatchingReport` y `format_matching_markdown(report: MatchingReport) -> str`. El proveedor inyectado permite los casos controlados de prueba. Cada resultado por variante incluye perfil, par, longitud, decisión y motivo del prefiltro, veredicto y nota opcionales. Contadores como pares numerador/denominador.

- [ ] Escribir `test_matching_measures_prefilter_and_unjustified_recommendations` con un proveedor simulado. Comprobar un descarte correcto, una apta perdida, una recomendación injustificada y una decisión de prefiltro distinta de la etiqueta. Afirmar que los descartes nunca se envían a puntuar y que tanto el falso positivo de recomendación como la exactitud del veredicto usan solo respuestas válidas (`returned=True`) como denominador.
- [ ] Escribir `test_matching_excludes_unscored_from_order`. Para notas completas A=80, B=60, C=60 y extractos A=50, B=70, C=70, comprobar dos inversiones y cero transiciones de empate en tres comparaciones. Añadir una oferta sin respuesta válida y comprobar que su nota es ausente y el denominador no cambia. Cubrir también una transición de empate a orden estricto.
- [ ] Escribir `test_matching_reports_empty_groups`. Comprobar cobertura cuando todos los casos se descartan o cuando el proveedor no devuelve respuestas válidas. Afirmar que el Markdown muestra «no disponible» cuando corresponda.
- [ ] Ejecutar `uv run pytest -q tests/test_matching_eval.py` y verificar RED de los contratos nuevos.
- [ ] Implementar el flujo y el informe. Construir un `Job` sintético con `source="eval"` por caso (nunca `"manual"`, que omite el prefiltro), llamar a `evaluate_prefilter` y pasar solo los admitidos a `run_evaluation` por perfil y longitud. Al adaptar a `EvalCase`, usar constantes neutras (`category="borderline"`, `min_score=0.0`, `max_score=100.0`, `expected_rank_tier=1`) sin incorporar sus bandas a las métricas nuevas. Calcular la exactitud del veredicto y las recomendaciones injustificadas solo sobre `CaseOutcome.returned=True` (sin reutilizar `EvalReport.verdict_accuracy`, que incluye ausencias en el denominador) y conservar las notas válidas de cero. Mantener el orden de salida por perfil, longitud e ID, indicar en el informe que con `heuristic` el veredicto, la nota y el orden solo verifican el flujo y omitir tiempo de ejecución en el informe determinista.
- [ ] Ejecutar `uv run pytest -q tests/test_matching_eval.py tests/test_evals.py` y Ruff. Revisar y crear commit local.

### Task 3: Comando, línea base y verificación

**Archivos:** modificar `src/jobradar/__main__.py`, `tests/test_matching_eval.py`, `README.md` y `README.en.md`.

**Interfaz:** `python -m jobradar eval-matching [--out RUTA]`. Instancia solo `DeterministicHeuristicProvider`, escribe Markdown a stdout y, si se indicó `--out`, al archivo solicitado.

- [ ] Escribir `test_cli_eval_matching_is_offline_and_reproducible`. Bloquear durante la prueba las conexiones de red y la apertura de SQLite, y aislar la configuración parcheando `Settings` o ejecutando en subproceso con `JOBOFFERS_HOME` temporal. Comprobar dos salidas iguales, 24 casos y equivalencia entre stdout y archivo. Afirmar que `--provider gemini` se rechaza en este comando. Mantener la prueba existente de `eval`.
- [ ] Ejecutar `uv run pytest -q tests/test_matching_eval.py -k cli` y verificar RED por subcomando ausente.
- [ ] Registrar el comando y documentar cómo interpretar cobertura, recomendación y orden en ambos README, dejando claro que con `heuristic` veredicto, nota y orden solo verifican el flujo y únicamente los hallazgos del prefiltro justifican cambios de producción.
- [ ] Generar la línea base con `uv run python -m jobradar eval-matching --out RUTA_TEMPORAL/matching-es-v1.md`, usando un directorio temporal existente. Revisar las discrepancias por perfil y longitud. Conservar el informe en el espacio del plan y anotar qué ajuste del prefiltro se justifica, si hay evidencia suficiente.
- [ ] Ejecutar `uv run ruff check src tests`, `uv run pytest -q` y `git diff --check`. Construir el wheel, instalarlo en un entorno limpio y ejecutar ambos comandos desde otra carpeta. Verificar los 24 casos del nuevo banco y el acceso al banco original.
- [ ] Revisar aceptación y resultados, crear el commit local y solicitar la revisión independiente del diff exacto. Registrar veredicto y control local en `progress.md`.
