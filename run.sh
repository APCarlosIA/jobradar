#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if ! command -v uv >/dev/null 2>&1; then
  echo "Error: 'uv' no está instalado. Instálalo con: brew install uv"
  exit 1
fi

if [ ! -f .env ] && [ -f .env.example ]; then
  (umask 077 && cp .env.example .env)
  echo "Creado .env desde .env.example"
fi

uv sync --python 3.12
exec uv run joboffers
