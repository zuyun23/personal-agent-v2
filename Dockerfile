FROM ghcr.io/astral-sh/uv:0.12.23 AS uv

FROM python:3.13-slim-bookworm
COPY --from=uv /uv /usr/local/bin/uv
# One thread for numbers: more only get into each other's way with texts this short.
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_PROJECT_ENVIRONMENT=/opt/venv \
    OPENBLAS_NUM_THREADS=1 \
    UV_PYTHON_DOWNLOADS=never PATH="/opt/venv/bin:$PATH"
WORKDIR /srv/backend
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --locked --no-dev --no-cache && useradd --uid 10001 --create-home agent
COPY backend ./
COPY web /srv/web
USER agent
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=5 \
    CMD python -c "import urllib.request as r; r.urlopen('http://127.0.0.1:8000/api/health', timeout=3)"
# One process on purpose: it is the one that runs the turns.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --factory --host 0.0.0.0 --port 8000 --timeout-graceful-shutdown 2"]
