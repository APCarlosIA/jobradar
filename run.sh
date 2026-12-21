#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if ! command -v uv >/dev/null 2>&1; then
  echo "Error: 'uv' no está instalado. Instálalo con: brew install uv"
  exit 1
fi

if [ ! -f .env ] && [ -f .env.example ]; then
  cp .env.example .env
  echo "Creado .env desde .env.example"
fi

uv sync --python 3.12
uv run python -m jobradar init-db

PORT_VAL="${PORT:-}"
if [ -z "$PORT_VAL" ] && [ -f .env ]; then
  PORT_VAL="$(grep -E '^PORT=' .env | tail -n1 | cut -d'=' -f2 | tr -d '[:space:]')"
fi
PORT_VAL="${PORT_VAL:-8000}"

URL="http://127.0.0.1:${PORT_VAL}"
echo "Iniciando Job Radar en $URL ..."

if command -v open >/dev/null 2>&1; then
  (sleep 1.5 && open "$URL") >/dev/null 2>&1 &
fi

exec uv run uvicorn jobradar.web.app:app --no-access-log --host 127.0.0.1 --port "$PORT_VAL"
