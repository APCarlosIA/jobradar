# Prudencia del puntuador ante descripciones incompletas

Propuesta derivada de la evaluación real de `matching-es-v1` con `gemini-helium-medium` (29 de diciembre de 2026).

## Problema medido

En la línea base real sobre `matching-es-v1` (con `role_aliases` activos, 18 ofertas puntuadas, 100% de cobertura):

- Con **descripción completa**, el puntuador acertó **9/9 veredictos (100%)** y produjo **0/9 recomendaciones injustificadas**.
- Con **extracto breve**, produjo **1 recomendación injustificada** en Administración (`adm-aleman`, caso 8: `aplicar` con **80,2** frente a `descartar` con 42,5 en descripción completa, +37,7 puntos) porque el extracto queda cortado justo al anunciar `Requisitos imprescindibles:`.
- Además, en los **tres perfiles** la oferta con requisito excluyente ausente en el extracto subió entre +32,3 y +37,8 puntos (`adm-aleman` 80,2, `log-adr` 72,4, `sw-titulo` 82,8), provocando **4/9 inversiones de orden** respecto a ofertas realmente aptas.

Al mismo tiempo, el banco incluye extractos breves pero completos (~230–250 caracteres: `adm-facturacion`, `log-trafico`, `sw-backend`) que sí listan tareas y requisitos y deben conservar el veredicto `aplicar`. Por tanto, **no sirve un umbral rígido por longitud de texto**: el criterio debe basarse en la evidencia presente en la descripción.

## Solución

Añadir una regla explícita y general de **prudencia ante evidencia incompleta** en el prompt de puntuación (`src/jobradar/scoring/prompts.py`) e incrementar `PROMPT_VERSION` de `"v3"` a `"v4"` para invalidar limpiamente la caché de puntuaciones antiguas.

### Cambios concretos

1. **Regla de prudencia en `build_batch_scoring_messages` (`src/jobradar/scoring/prompts.py`):**
   - En `REGLAS OBLIGATORIAS DE VEREDICTO Y SALARIO`:
     - Si la descripción es un extracto incompleto, queda cortada (por ejemplo, anuncia requisitos sin detallarlos) o omite tareas concretas o requisitos esenciales para valorar el encaje, **NO uses `"aplicar"`** (usa `"guardar"` salvo que exista un motivo claro de `"descartar"`), indícalo explícitamente en `riesgos` y modera `encaje_tecnico` (≤ 65) en lugar de asumir requisitos no visibles.
     - Si la descripción es breve pero sí detalla tareas y requisitos concretos, evalúala normalmente sin penalizarla por su extensión.
2. **Versión del prompt (`PROMPT_VERSION = "v4"`):**
   - Actualiza el identificador incluido en el hash de caché (`scorer.py`) sin modificar `compute_weighted_score`, el prefiltro ni el esquema JSON de salida.
3. **Documentación (`README.md`, `README.en.md`):**
   - Breve mención en la sección de puntuación/evaluación sobre la prudencia ante descripciones incompletas o recortadas.

## Criterios de aceptación

1. `PROMPT_VERSION == "v4"` y el prompt incluye las reglas de prudencia ante descripciones incompletas y de no penalización de descripciones breves pero completas (cubierto en `tests/test_prompts.py`).
2. El hash de caché de puntuación cambia con `PROMPT_VERSION = "v4"` y no se altera `compute_weighted_score`, el prefiltro ni `src/jobradar/evals/matching_dataset.json`.
3. `uv run ruff check src tests`, `uv run pytest -q`, `git diff --check`, `eval` (`heuristic` 20/20, 4/4 trampa) y `eval-matching` (`heuristic`, 24 casos) pasan sin regresiones.
4. **Validación comparativa real (autorizada con `gemini-helium-medium`, `useG1Credits=false`):** repetir `matching-es-v1` (con `role_aliases` en memoria) y comparar contra la línea base anterior (`v3`):
   - **0/9 recomendaciones injustificadas** en extracto (en particular `adm-aleman` pasa de `aplicar` a `guardar`).
   - Se mantiene **9/9** en descripciones completas y **`aplicar`** en los 3 extractos completos (`adm-facturacion`, `log-trafico`, `sw-backend`).
   - Disminuyen las notas infladas en los 3 extractos sin requisitos (`adm-aleman`, `log-adr`, `sw-titulo`) y se documenta el impacto real en inversiones de orden.

## Alcance y restricciones

- Sin dependencias nuevas, sin cambios en el prefiltro ni en `compute_weighted_score`, sin modificar `matching_dataset.json`, sin reglas ad-hoc sobre textos concretos del banco.
- La validación con LLM real usa únicamente Antigravity OAuth con cuota base (`useG1Credits=false`), cero créditos adicionales.
