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
# without these every gunicorn worker compiled Django and every dependency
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
# Threads let a worker answer the requests htmx sends side by side (a page and
# its panel) instead of queueing them behind each other. Each thread keeps its
# own database connection (CONN_MAX_AGE in config/settings.py).
CMD ["sh", "-c", "uv run manage.py migrate && uv run gunicorn config.wsgi:application -b 0.0.0.0:${PORT:-8000} -w ${GUNICORN_WORKERS:-2} --threads ${GUNICORN_THREADS:-4}"]
