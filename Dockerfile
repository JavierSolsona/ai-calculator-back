# Development image for ai-calculator-back: Django's runserver with autoreload.
# Used by docker-compose.yml, which bind-mounts the source into /app so host edits
# reload the server. Not a production image.

FROM ghcr.io/astral-sh/uv:0.13.10 AS uv

FROM python:3.12-slim-bookworm

COPY --from=uv /uv /uvx /usr/local/bin/

# The virtualenv lives outside /app: the compose bind mount replaces /app with the host
# source, which would hide a venv at /app/.venv (and the host's own .venv must not be
# used inside the container).
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_LINK_MODE=copy \
    PATH=/opt/venv/bin:$PATH

# The non-root user cannot write to the bind-mounted /app (owned by the host user), so
# coverage keeps its data file in /tmp.
ENV COVERAGE_FILE=/tmp/.coverage

RUN groupadd --system app && useradd --system --gid app --home-dir /app app

WORKDIR /app

# Install the locked dependencies first so this layer is cached until they change.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-install-project --no-cache

# Copy the source so the image also works without the bind mount.
COPY --chown=app:app . .
COPY --chmod=755 docker/entrypoint.sh /usr/local/bin/entrypoint.sh

USER app

EXPOSE 8000

ENTRYPOINT ["entrypoint.sh"]
CMD ["python", "manage.py", "runserver", "0.0.0.0:8000"]
