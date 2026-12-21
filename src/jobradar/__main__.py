"""Punto de entrada CLI: `python -m jobradar <comando>`."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import threading
import time
import webbrowser

import uvicorn

from jobradar.config import BASE_DIR, get_settings
from jobradar.db import (
    get_engine,
    get_session_factory,
    init_db,
    prune_filtered_descriptions,
    vacuum_sqlite,
)
from jobradar.fixtures_loader import load_sample_fixtures_if_empty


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


def cmd_launch() -> int:
    """Comando global `joboffers`: inicializa DB, abre el navegador y lanza la web."""
    os.chdir(BASE_DIR)
    cmd_init_db()
    settings = get_settings()
    url = f"http://127.0.0.1:{settings.port}"
    print(f"Iniciando Job Radar en {url} ...")
    open_url = url
    if settings.app_auth_token.strip():
        from jobradar.web.app import mint_login_ticket  # mismo proceso que uvicorn

        open_url = f"{url}/?ticket={mint_login_ticket()}"

    def _open_browser() -> None:
        time.sleep(1.2)
        if sys.platform == "darwin":
            subprocess.run(["open", open_url], check=False)
        else:
            webbrowser.open(open_url)

    threading.Thread(target=_open_browser, daemon=True).start()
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

    args = parser.parse_args(argv)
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

        summary = build_profile_summary()
        print(f"Perfil generado: {len(summary.skills)} skills, seniority={summary.seniority}")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
