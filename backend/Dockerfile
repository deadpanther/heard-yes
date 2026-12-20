# Backend API. Build from backend/:  docker build -t voice-agent-backend .
# Secrets come from the environment at run time (compose env_file), never from the image.
FROM python:3.12-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df

COPY --from=ghcr.io/astral-sh/uv:0.12.9@sha256:8b940d3a9d65bed080436972241af2e21c84b5e8c9193f7014ed71479ee795ff /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never \
    PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1

WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
# The public connector SDK is a locked local path dependency, installed as a regular (non-editable) wheel.
COPY connector_sdk ./connector_sdk
RUN uv sync --locked --no-dev --no-install-project

COPY app ./app
RUN useradd --system --uid 10001 --home-dir /app app && mkdir -p /app/data && chown app /app/data
USER app

# SQLite lives here: mount a volume so sessions, appointments and tickets survive the container.
ENV DATABASE_PATH=/app/data/ehr.db
VOLUME ["/app/data"]
EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)"]

# One active worker per business: live receivers and agent histories still belong to that worker.
# Our own JSON request log replaces uvicorn's access log, which would print session ids.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log"]
