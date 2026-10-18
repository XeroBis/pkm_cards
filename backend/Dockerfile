FROM python:3.14-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /usr/local/bin/

# Keep the venv outside /app: docker-compose bind-mounts ./backend over /app at
# runtime, and `uv run`/`uv sync` there would create/overwrite .venv directly
# on the host, colliding with a local uv-managed venv.
ENV UV_PROJECT_ENVIRONMENT=/opt/venv

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

COPY . .

EXPOSE 8000

CMD ["/bin/sh", "-c", "/opt/venv/bin/alembic upgrade head && /opt/venv/bin/uvicorn app:app --host 0.0.0.0 --port 8000 --reload"]
