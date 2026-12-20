FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DATABASE_URL=sqlite:////data/jobradar.db \
    PROFILE_DIR=/data/profile \
    INBOX_DIR=/data/inbox \
    CONFIG_DIR=/app/config \
    FIXTURES_DIR=/app/fixtures \
    PORT=8000

WORKDIR /app

# Copiar metadatos y código fuente e instalar paquete en modo editable
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --upgrade pip && pip install --no-cache-dir -e .

# Copiar configuración y fixtures de demostración
COPY config ./config
COPY fixtures ./fixtures

# Crear usuario no root y volumen persistente para SQLite/perfil
RUN addgroup --system appgroup \
    && adduser --system --ingroup appgroup --home /home/appuser appuser \
    && mkdir -p /data/profile /data/inbox /app/src/jobradar/web/static \
    && chown -R appuser:appgroup /app /data

VOLUME ["/data"]

USER appuser

EXPOSE 8000

CMD ["sh", "-c", "exec uvicorn jobradar.web.app:app --host 0.0.0.0 --port ${PORT:-8000}"]
