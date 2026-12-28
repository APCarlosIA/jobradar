"""Gestor de refresco de fuentes en segundo plano con lock anti-solapamiento."""

from __future__ import annotations

from dataclasses import dataclass
import logging
import threading

from jobradar.db import get_session_factory
from jobradar.fixtures_loader import source_label
from jobradar.ingestion.pipeline import run_ingestion
from jobradar.profile.preferences import load_preferences
from jobradar.scoring.prefilter import run_prefilter_if_needed

logger = logging.getLogger(__name__)

# Exclusión mutua entre refresco manual, refresco programado y scoring manual (evita inserts duplicados y doble coste LLM)
pipeline_lock = threading.Lock()


@dataclass(frozen=True)
class RefreshState:
    """Instantánea inmutable del estado del refresco para renderizar en UI."""

    running: bool = False
    completed: int = 0
    total: int = 0
    current_source: str = ""
    message: str | None = None
    is_error: bool = False


class RefreshManager:
    """Ejecuta `run_ingestion` + `run_prefilter_if_needed` en un hilo de fondo evitando solapamientos."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state = RefreshState()

    def get_state(self) -> RefreshState:
        with self._lock:
            return self._state

    def start(self) -> bool:
        """Lanza el refresco en segundo plano. Devuelve False si ya hay uno en curso."""
        with self._lock:
            if self._state.running:
                return False
            self._state = RefreshState(
                running=True,
                completed=0,
                total=0,
                current_source="",
                message="Actualizando fuentes en segundo plano...",
                is_error=False,
            )

        thread = threading.Thread(target=self._run_worker, name="jobradar-refresh", daemon=True)
        thread.start()
        return True

    def _on_progress(self, completed: int, total: int, source_name: str) -> None:
        with self._lock:
            self._state = RefreshState(
                running=True,
                completed=completed,
                total=total,
                current_source=source_name,
                message=f"Actualizando fuentes ({completed}/{total}) — última: {source_name}",
                is_error=False,
            )

    def _run_worker(self) -> None:
        try:
            factory = get_session_factory()
            with pipeline_lock, factory() as db:
                runs = run_ingestion(db, on_progress=self._on_progress)
                prefs = load_preferences()
                passed, filtered = run_prefilter_if_needed(db, prefs)

            inserted_total = sum(r.inserted_count for r in runs)
            errors = [r for r in runs if r.status == "error"]
            msg = (
                f"Fuentes actualizadas: {inserted_total} ofertas nuevas "
                f"({passed} listas para puntuar, {filtered} filtradas por reglas)."
            )
            if errors:
                msg += f" Errores en {len(errors)} fuente(s): " + ", ".join(r.source_name for r in errors)
            # Solo el nombre: el detalle lleva los puestos consultados
            partial = [source_label(r.source_name) for r in runs if r.status == "ok" and r.error_message]
            if partial:
                msg += f" Resultados parciales en {len(partial)} fuente(s): " + ", ".join(partial)

            with self._lock:
                self._state = RefreshState(
                    running=False,
                    completed=len(runs),
                    total=len(runs),
                    current_source="",
                    message=msg,
                    is_error=False,
                )
        except Exception as exc:  # noqa: BLE001
            logger.exception("Error inesperado durante el refresco en segundo plano")
            with self._lock:
                self._state = RefreshState(
                    running=False,
                    completed=0,
                    total=0,
                    current_source="",
                    message=f"Error al refrescar fuentes: {exc}",
                    is_error=True,
                )


refresh_manager = RefreshManager()
