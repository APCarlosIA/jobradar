"""Punto de entrada CLI: `python -m jobradar <comando>`."""

from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

import httpx
import uvicorn

from jobradar.config import DATA_DIR, ENV_FILE, ensure_data_dir, get_settings
from jobradar.db import (
    get_engine,
    get_session_factory,
    init_db,
    prune_filtered_descriptions,
    vacuum_sqlite,
)
from jobradar.fixtures_loader import load_sample_fixtures_if_empty
from jobradar.profile.preferences import has_configured_profile


def cmd_init_db() -> int:
    """Inicializa la base de datos SQLite y carga fixtures si está vacía."""
    init_db()
    factory = get_session_factory()
    with factory() as db:
        loaded = load_sample_fixtures_if_empty(db)
    print(f"DB inicializada. Ofertas de ejemplo cargadas: {loaded}")
    return 0


def cmd_serve() -> int:
    """Arranca el servidor local exclusivamente en 127.0.0.1."""
    settings = get_settings()
    uvicorn.run("jobradar.web.app:app", host="127.0.0.1", port=settings.port, reload=False, access_log=False)
    return 0


def _port_busy(port: int) -> bool:
    # Conectar, no enlazar: un puerto en TIME_WAIT tras reiniciar no cuenta como ocupado.
    with socket.socket() as sock:
        sock.settimeout(1)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def _open_url(url: str) -> None:
    if sys.platform == "darwin":
        subprocess.run(["open", url], check=False)
    else:
        webbrowser.open(url)


def _open_when_ready(url: str, token: str, timeout: float = 30.0, path: str = "/") -> None:
    """Abre el navegador cuando `/health` responde; pasado el plazo, se rinde."""
    page = f"{url}{path}"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            # trust_env=False: un proxy del sistema no debe interceptar 127.0.0.1
            ready = httpx.get(f"{url}/health", timeout=1, trust_env=False).status_code == 200
        except httpx.HTTPError:
            ready = False
        if ready:
            if token:
                from jobradar.web.app import mint_login_ticket  # mismo proceso que uvicorn

                page = f"{page}?ticket={mint_login_ticket()}"
            _open_url(page)
            return
        time.sleep(0.2)
    print(f"El servidor tarda en responder. Ábrelo a mano: {page}")


def cmd_launch() -> int:
    """Comando global `joboffers`: inicializa DB, lanza la web y abre el navegador."""
    settings = get_settings()
    url = f"http://127.0.0.1:{settings.port}"
    if _port_busy(settings.port):
        print(
            f"El puerto {settings.port} ya está ocupado. Cierra el programa que lo usa o elige otro "
            f"con PORT=<número>, como variable de entorno o en {ENV_FILE}."
        )
        return 1
    ensure_data_dir()
    os.chdir(DATA_DIR)  # los DATABASE_URL relativos se resuelven contra la carpeta de datos
    cmd_init_db()
    print(f"Iniciando Job Radar en {url} ...")
    threading.Thread(
        target=_open_when_ready,
        args=(url, settings.app_auth_token.strip()),
        kwargs={"path": "/" if has_configured_profile() else "/profile"},
        daemon=True,
    ).start()
    uvicorn.run("jobradar.web.app:app", host="127.0.0.1", port=settings.port, reload=False, access_log=False)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="jobradar", description="Job Radar CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init-db", help="Inicializa SQLite y carga datos de ejemplo si está vacía")
    sub.add_parser("serve", help="Inicia la web local en 127.0.0.1:8000")

    prune_parser = sub.add_parser(
        "db-prune",
        help="Vacía descripciones de ofertas filtered_out antiguas y compacta SQLite con VACUUM",
    )
    prune_parser.add_argument("--days", type=int, default=14, help="Antigüedad mínima en días (por defecto 14)")
    prune_parser.add_argument("--no-vacuum", action="store_true", help="Omitir VACUUM tras limpiar")

    digest_parser = sub.add_parser(
        "digest",
        help="Envía (o previsualiza con --dry-run) el resumen diario de ofertas Top aplicables",
    )
    digest_parser.add_argument("--dry-run", action="store_true", help="Mostrar resumen sin enviar ni marcar notified_at")

    profile_parser = sub.add_parser("profile", help="Gestión del perfil del candidato")
    profile_sub = profile_parser.add_subparsers(dest="profile_action", required=True)
    profile_sub.add_parser("build", help="Genera profile/profile_summary.json")

    eval_parser = sub.add_parser("eval", help="Ejecuta el banco de evaluación del puntuador sobre un perfil ficticio")
    eval_parser.add_argument(
        "--provider",
        default="heuristic",
        help="Proveedor a evaluar: heuristic (por defecto, sin red) o gemini, groq, agy, compatible",
    )
    eval_parser.add_argument("--out", default="", help="Ruta opcional donde guardar el informe en Markdown")

    matching_parser = sub.add_parser("eval-matching", help="Evalúa el matching en perfiles ficticios sin red")
    matching_parser.add_argument("--out", type=Path, metavar="RUTA", help="Ruta opcional donde guardar el informe en Markdown")

    args = parser.parse_args(argv)
    if args.command == "eval-matching":
        from jobradar.evals.matching import format_matching_markdown, load_matching_suite, run_matching_evaluation
        from jobradar.evals.runner import DeterministicHeuristicProvider

        md = format_matching_markdown(run_matching_evaluation(load_matching_suite(), DeterministicHeuristicProvider()))
        if args.out:
            args.out.write_text(md, encoding="utf-8")
        print(md, end="")
        return 0
    if args.command == "eval":
        from jobradar.evals.runner import DeterministicHeuristicProvider, format_eval_markdown, run_evaluation
        from jobradar.scoring.providers import get_provider
        from jobradar.scoring.providers.base import ProviderError

        try:
            provider = (
                DeterministicHeuristicProvider()
                if args.provider.strip().lower() == "heuristic"
                else get_provider(args.provider)
            )
            md = format_eval_markdown(run_evaluation(provider))
        except ProviderError as exc:
            print(exc)
            return 1
        if args.out:
            Path(args.out).write_text(md, encoding="utf-8")
        print(md, end="")
        return 0
    if args.command == "init-db":
        return cmd_init_db()
    if args.command == "serve":
        return cmd_serve()
    if args.command == "db-prune":
        init_db()
        factory = get_session_factory()
        with factory() as db:
            pruned = prune_filtered_descriptions(db, older_than_days=args.days)
        if not args.no_vacuum:
            vacuum_sqlite(get_engine())
        print(f"Descripciones purgadas: {pruned} (VACUUM={'no' if args.no_vacuum else 'ok'})")
        return 0
    if args.command == "digest":
        from jobradar.notifications import send_daily_digest

        init_db()
        factory = get_session_factory()
        with factory() as db:
            res = send_daily_digest(db, dry_run=args.dry_run)
        if res["count"] == 0:
            print("Sin ofertas nuevas aplicables por encima del umbral.")
        else:
            print(res["message"])
            if not args.dry_run:
                print(
                    f"\nEnviado -> telegram={res['telegram_sent']}, desktop={res['desktop_sent']}"
                )
        return 0
    if args.command == "profile" and args.profile_action == "build":
        from jobradar.profile.builder import build_profile_summary
        from jobradar.profile.extractor import UnreadableCvError

        ensure_data_dir()  # sin init_db: si no, `profile/` crearía la carpeta con permisos abiertos
        try:
            summary = build_profile_summary()
        except UnreadableCvError as exc:
            print(exc)
            return 1
        print(f"Perfil generado: {len(summary.skills)} skills, seniority={summary.seniority}")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
