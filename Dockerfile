FROM python:3.13.16-slim-bookworm AS build

# uv from PyPI rather than its ghcr image. psycopg[binary] ships its own libpq,
# so no compiler or libpq-dev is needed to install anything.
RUN pip install --no-cache-dir uv==0.12.24
# UV_COMPILE_BYTECODE: the venv's .pyc are built here. PYTHONDONTWRITEBYTECODE
# stops writing them at runtime, so without it every boot compiled Django and
# every dependency from source: ~12 s of CPU on the droplet, enough to miss
# kamal-proxy's 30 s health check when the droplet is busy.
ENV UV_NO_CACHE=1 UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy
WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-dev --no-install-project
COPY . .
# The app's own code, compiled for the same reason as the venv.
RUN .venv/bin/python -m compileall -q -j 0 apps config observability mcp_server

# collectstatic only needs settings.py to import cleanly; it never touches
# INTEGRATIONS_ENCRYPTION_KEY's value (that's read lazily by the Fernet cipher
# at usage time in apps/integrations/skylight/crypto.py). Scope the placeholder
# to this RUN via ARG (not ENV) so it never bakes into the image/runtime env --
# the real key must still come from Kamal at deploy time.
ARG INTEGRATIONS_ENCRYPTION_KEY=collectstatic-build-time-placeholder
RUN INTEGRATIONS_ENCRYPTION_KEY=${INTEGRATIONS_ENCRYPTION_KEY} .venv/bin/python manage.py collectstatic --noinput


FROM python:3.13.16-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH="/app" \
    PATH="/app/.venv/bin:$PATH"
WORKDIR /app
COPY --from=build /app /app

RUN useradd --system --no-create-home app
USER app

EXPOSE 8000
# Django and the MCP server (mcp.vtodo.crowdersoup.com) in one ASGI app
# (config/asgi.py). kamal-proxy sets X-Forwarded-*, so trust it. One worker:
# requests run side by side on threads, and uvicorn starts each extra worker
# with spawn, not fork, so every one costs a full copy of Django (~115 MB).
CMD ["sh", "-c", "python manage.py migrate --noinput && exec uvicorn config.asgi:application --host 0.0.0.0 --port ${PORT:-8000} --workers ${WEB_WORKERS:-1} --proxy-headers --forwarded-allow-ips '*'"]
