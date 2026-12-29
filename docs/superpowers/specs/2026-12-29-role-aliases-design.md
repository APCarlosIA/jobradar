# Variantes explícitas de título (`role_aliases`) para el prefiltro

Propuesta aprobada tras la línea base `matching-es-v1` (29 de diciembre de 2026).

## Problema

La línea base `matching-es-v1` mostró que el prefiltro descarta **1/2 ofertas aptas** en cada perfil (`adm-oficina`, `log-trafico` y `sw-apis`, 6 casos de 24) porque sus títulos usan denominaciones equivalentes distintas de los literales en `target_roles` (*Auxiliar de oficina*, *Jefe de tráfico y expediciones* y *Programador/a Python (APIs y servicios)*).

Añadir muchos sinónimos directamente en `target_roles` tiene dos efectos indeseados:
1. Agota el cupo de consultas externas (`search_terms(..., limit=5)` y `search_queries`), desplazando términos de `want_more` o ciudades.
2. Envía términos adicionales a APIs de terceros que el usuario solo quería aceptar en el filtrado local.

## Solución

Añadir en `Preferences` el campo opcional `role_aliases: list[str] = Field(default_factory=list)` para variantes de título que el usuario acepta explícitamente en el filtrado local, sin alterar las consultas enviadas a buscadores externos.

No se introduce un diccionario automático global de sinónimos porque en España la equivalencia depende del perfil y del nivel de responsabilidad: el usuario decide qué títulos equivalentes acepta.

## Comportamiento

### 1. Modelo y búsquedas externas (`preferences.py`)

- `Preferences.role_aliases: list[str] = Field(default_factory=list)`, validado con la misma limpieza que `target_roles` (descarta cadenas vacías o sin caracteres alfanuméricos).
- Retrocompatibilidad total: los archivos `preferences.yaml` existentes sin `role_aliases` cargan con `[]`.
- Helper `Preferences.all_target_roles() -> list[str]` que devuelve `target_roles` seguido de `role_aliases`, sin duplicados por `strip().casefold()`.
- **Aislamiento de consultas externas:** `search_terms()` y `search_queries()` siguen usando **únicamente `prefs.target_roles`** (nunca `role_aliases`), al igual que la generación de consultas a la API pública de ECyL en `regional.py`.

### 2. Prefiltro, fuentes locales y prompt (`prefilter.py`, `regional.py`, `hackernews.py`, `prompts.py`)

- `evaluate_prefilter(job, prefs)` evalúa el encaje de título usando `prefs.all_target_roles()`.
- Todas las reglas de exclusión permanecen intactas: `EXCLUDED_LEVEL_RE`, ubicación, modalidad, `dealbreakers`, `blacklist_companies`, antigüedad (`max_age_days` / `ats_max_age_days`) y reglas de IA cuando algún puesto o alias apunta explícitamente a IA.
- Los filtros locales post-descarga de `regional.py` (Feina Activa y ECyL) y `hackernews.py` usan también `prefs.all_target_roles()`, de modo que una oferta admitida por alias en el prefiltro no se pierda antes en el filtro local del feed.
- En `prompts.py`: si `prefs.role_aliases` está vacío, el prompt no cambia ni un byte. Si contiene valores, añade la línea `- Variantes de título aceptadas: ...` junto a `Roles objetivo` para evitar que un LLM penalice un título aceptado explícitamente por el usuario.

### 3. Interfaz web de Perfil (`routes.py`, `profile.html`)

- Nuevo campo opcional `role_aliases` bajo `target_roles` en la sección «Qué buscas» de `/profile`, con etiqueta clara indicando que solo se usa en el prefiltro local y no se envía a buscadores externos.
- `POST /profile` persiste `role_aliases=_split_csv_lines(role_aliases)` en `preferences.yaml` y conserva los valores tecleados ante un rechazo de validación (`reject`), siguiendo el mismo patrón de guardado que el resto de preferencias.

### 4. Validación sobre `matching-es-v1`

- El banco congelado `src/jobradar/evals/matching_dataset.json` **no se modifica**: mantiene sus perfiles sin `role_aliases` para preservar la línea base histórica.
- Una prueba contrafactual sobre `matching-es-v1` (en memoria, asignando `Auxiliar de oficina`, `Jefe de tráfico y expediciones` y `Programador/a Python` a `role_aliases`) verifica que las aptas descartadas bajan de **1/2 a 0/2** en los tres perfiles (6/6 versiones recuperadas) y que las otras 18 decisiones no cambian.

## Criterios de aceptación

1. `Preferences` carga YAML sin `role_aliases` como `[]` y valida/guarda `role_aliases` no vacíos.
2. `search_terms`, `search_queries` y las consultas HTTP de ECyL ignoran `role_aliases`.
3. `evaluate_prefilter`, el filtro local de `regional.py` y `hackernews.py` admiten títulos coincidentes con `role_aliases` y mantienen intactas todas las exclusiones (nivel de mando, ubicación, modalidad, `dealbreakers`, `blacklist`).
4. `prompts.py` permanece idéntico con `role_aliases=[]` e incluye las variantes cuando no está vacío.
5. `/profile` muestra, guarda y conserva `role_aliases` en `preferences.yaml`.
6. La prueba contrafactual sobre `matching-es-v1` confirma 0/2 aptas perdidas por perfil y 0 regresiones en los otros 18 casos.
7. `uv run ruff check src tests`, `uv run pytest -q` y `git diff --check` pasan sin dependencias nuevas ni llamadas externas.

## Alcance y restricciones

- Sin dependencias nuevas, sin cambios en el banco `matching-es-v1` congelado, sin llamadas de red ni datos personales reales.
- No se añaden diccionarios automáticos globales ni sugerencias automáticas en esta iteración (YAGNI).
- Las comprobaciones autenticadas de Adzuna e InfoJobs siguen pendientes por separado.
