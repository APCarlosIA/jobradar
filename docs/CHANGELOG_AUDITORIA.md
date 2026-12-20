# Changelog de Auditoría (H-01 a H-22) — Job Radar

**Rama:** `fix/auditoria-2026-12`  
**Referencia:** `REVISION_JOB_RADAR.md`  
**Resultado de suite:** 81 tests pasando (`pytest`), 0 errores de `ruff check src tests`.

| ID | Severidad | Estado | Commit | Cobertura / Verificación |
| --- | --- | --- | --- | --- |
| **H-01** | Crítico | **Arreglado** *(historial Git pendiente de decisión del usuario)* | `4d2ce8d` | `git grep` limpio sin PII en árbol actual; `tests/test_profile.py` actualizado con datos ficticios. |
| **H-02** | Crítico | **Arreglado** | `3df5d1a` | `tests/test_writer.py::test_writer_prompt_does_not_truncate_projects_or_linkedin`, `tests/test_profile.py::test_build_profile_summary_creates_cached_json`. |
| **H-03** | Alto | **Arreglado** | `7a9a8b4` | `tests/test_web.py::test_web_pagination_sort_source_filter_prg_kanban_and_doc_download` + verificado payload en copia DB (149 KB vs 5,83 MB). |
| **H-04** | Alto | **Arreglado** | `9f6fd88` | `tests/test_profile.py::test_sanitizer_does_not_corrupt_c_cpp_or_year_sequences`. |
| **H-05** | Alto | **Arreglado** | `9f6fd88` | `tests/test_sources.py::test_robots_fail_closed_and_linkedin_denylist`. |
| **H-06** | Alto | **Arreglado** | `9f6fd88` | `tests/test_dedup.py::test_canonicalize_url_rejects_non_http_schemes_and_strips_extra_tracking`, `tests/test_sources.py::test_robots_fail_closed_and_linkedin_denylist`. |
| **H-07** | Alto | **Arreglado** | `9119983` | `tests/test_scoring_schema.py::test_agy_provider_defaults_to_single_batch_per_invocation`. |
| **H-08** | Alto | **Arreglado** | `4d2ce8d`, `3df5d1a` | `tests/test_scoring_schema.py::test_scoring_prompt_interpolates_salary_cities_and_remote_preference`. |
| **H-09** | Alto | **Arreglado** | `9119983` | `tests/test_providers.py::test_gemini_uses_response_schema_and_zero_temperature`, `test_extract_json_array_preserves_valid_items_when_one_is_malformed`. |
| **H-10** | Alto | **Arreglado** | `9f6fd88` | `tests/test_sources.py::test_parse_salary_handles_european_and_us_formats`. |
| **H-11** | Alto | **Arreglado** | `9f6fd88` | `tests/test_prefilter.py::test_prefilter_allows_ai_engineer_in_business_verticals_and_respects_negated_dealbreakers`. |
| **H-12** | Alto | **Arreglado** | `3df5d1a` | `tests/test_writer.py::test_writer_prompt_includes_gaps_reasons_risks_and_comparison`, `test_writer_supports_gap_plan_and_persists_generated_doc`. |
| **H-13** | Medio | **Arreglado** | `ba540bc` | `.venv` reconstruido (`uv sync --python 3.12`), `.venv/bin/uvicorn` y `.venv/bin/ruff` operativos; `PORT` respetado en `run.sh` y `base.html`. |
| **H-14** | Medio | **Parcial** | `041a459` | Errores parciales por empresa en `ATSSource` registrados y cubiertos en `tests/test_dedup.py::test_run_ingestion_isolates_failing_source_and_records_partial_errors`. Enriquecimiento de cuerpo en SmartRecruiters dejado en `docs/backlog.md` (#7). |
| **H-15** | Medio | **Arreglado** | `041a459` | `tests/test_linkedin_parser.py::test_linkedin_imap_deletes_processed_when_enabled` (movimiento seguro a `JobRadar/Processed` post-commit). Fixture real de email pendiente de activar IMAP (`docs/backlog.md` #5). |
| **H-16** | Medio | **Arreglado** | `9f6fd88` | `tests/test_dedup.py::test_build_dedup_key_normalizes_remote_location_variants`, `tests/test_sources.py::test_infer_remote_type_respects_negations`. |
| **H-17** | Medio | **Arreglado** | `9119983` | `tests/test_scoring_schema.py::test_sqlite_enables_wal_and_lightweight_migration` + verificado WAL y 3.328 registros intactos en copia de `jobradar.db`. |
| **H-18** | Medio | **Arreglado** | `7a9a8b4` | `tests/test_web.py::test_web_pagination_sort_source_filter_prg_kanban_and_doc_download` (paginación, PRG 303, filtro `source`, ordenación `sort`, copiar/descargar `.md`, estados de carga, confirmación al borrar). |
| **H-19** | Medio | **Arreglado** | `3df5d1a` | `tests/test_project_proposals.py::test_get_top_jobs_and_gaps_normalizes_aliases_and_case`, `tests/test_profile.py::test_build_profile_summary_reads_seniority_from_preferences`, `tests/test_prefilter.py::test_prefilter_respects_remote_min_preference_remote`. Se eliminó `use_llm` (código muerto) y se conectó `remote_min_preference`. |
| **H-20** | Medio | **Arreglado** | `9119983` | `tests/test_scoring_schema.py::test_compute_score_hash_includes_salary_and_tail_description`. |
| **H-21** | Bajo | **Arreglado** | `4d2ce8d`, `041a459` | `ruff check src tests` → 0 errores; `logging` añadido; tests de `writer.py`, `run_scheduled_refresh`, `manual.py` y `run_ingestion` añadidos; `docs/.DS_Store` eliminado del índice; a11y básica en formularios. Assets CDN offline diferido a `docs/backlog.md` (#9). |
| **H-22** | Bajo | **Arreglado** | `041a459` | `README.md`, `config/companies.yaml` y `docs/specs/2026-12-19-job-radar-design.md` actualizados al estado real. |

---

## Cierre de hallazgos Altos de la Re-auditoría Independiente (`REVISION_JOB_RADAR_v2.md`)

| ID | Severidad | Estado | Cobertura / Verificación |
| --- | --- | --- | --- |
| **A-01** | Alto | **Arreglado** | Validación por salto de redirección (máx. 5 saltos) + límite 2 MB en `src/jobradar/sources/manual.py`; cubierto por `tests/test_sources.py::test_manual_fetch_blocks_redirect_to_loopback_or_linkedin`. |
| **A-02** | Alto | **Arreglado** | `compute_score_hash` excluye salarios estimados por LLM, usa `clip_job_description` y se calcula tras actualizar salario en `src/jobradar/scoring/scorer.py`; cubierto por `tests/test_scoring_schema.py::test_compute_score_hash_includes_salary_and_tail_description`. |
