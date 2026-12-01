FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH="/app" \
    UV_NO_DEV=1 \
    UV_NO_CACHE=1

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq-dev gcc \
    && rm -rf /var/lib/apt/lists/*

# Install uv
RUN pip install --no-cache-dir uv

COPY pyproject.toml uv.lock* ./
# Bytecode compiled at build time (compileall, for the venv here and the app
# below). PYTHONDONTWRITEBYTECODE stops writing .pyc at runtime, so
# without these every web worker compiled Django and every dependency
# from source when it booted: ~12 s of CPU per worker on the droplet,
# enough to miss kamal-proxy's 30 s health check when the droplet is busy.
RUN uv sync --no-dev && rm -rf /root/.cache/uv \
    && .venv/bin/python -m compileall -q -j 0 .venv/lib

COPY . .
RUN .venv/bin/python -m compileall -q -j 0 apps config observability mcp_server

# collectstatic only needs settings.py to import cleanly; it never touches
# INTEGRATIONS_ENCRYPTION_KEY's value (that's read lazily by the Fernet cipher
# at usage time in apps/integrations/skylight/crypto.py). Scope the placeholder
# to this RUN via ARG (not ENV) so it never bakes into the image/runtime env --
# the real key must still come from Kamal at deploy time.
ARG INTEGRATIONS_ENCRYPTION_KEY=collectstatic-build-time-placeholder
RUN INTEGRATIONS_ENCRYPTION_KEY=${INTEGRATIONS_ENCRYPTION_KEY} uv run manage.py collectstatic --noinput

RUN addgroup --system app && adduser --system --ingroup app app \
    && chown -R app:app /app
USER app

EXPOSE 8000
# Django and the MCP server (mcp.vtodo.crowdersoup.com) in one ASGI app
# (config/asgi.py). kamal-proxy sets X-Forwarded-*, so trust it. One worker:
# requests run side by side on threads, and uvicorn starts each extra worker
# with spawn, not fork, so every one costs a full copy of Django (~115 MB).
CMD ["sh", "-c", "uv run manage.py migrate && exec uv run uvicorn config.asgi:application --host 0.0.0.0 --port ${PORT:-8000} --workers ${WEB_WORKERS:-1} --proxy-headers --forwarded-allow-ips '*'"]
