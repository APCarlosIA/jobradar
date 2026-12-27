FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    JOBOFFERS_HOME=/data \
    PORT=8000

WORKDIR /app

# Instalar dependencias exactas de uv.lock (build reproducible) en /app/.venv
COPY --from=ghcr.io/astral-sh/uv:0.13.9@sha256:d3b601f0c7b118bc1753febf7c41cc80981df678445e0254284eecf84db79a7d /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src
# Configuración y fixtures de demostración: el build los necesita
COPY config ./config
COPY fixtures ./fixtures
RUN uv sync --frozen --no-dev
ENV PATH="/app/.venv/bin:$PATH"

# Crear usuario no root y volumen persistente para SQLite/perfil
RUN addgroup --system appgroup \
    && adduser --system --ingroup appgroup --home /home/appuser appuser \
    && mkdir -p /data/profile /data/inbox /app/src/jobradar/web/static \
    && chown -R appuser:appgroup /data /app/src/jobradar/web/static

VOLUME ["/data"]

USER appuser

EXPOSE 8000

CMD ["sh", "-c", "exec uvicorn jobradar.web.app:app --no-access-log --host 0.0.0.0 --port ${PORT:-8000}"]
