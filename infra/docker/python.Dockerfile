# syntax=docker/dockerfile:1
# One image recipe for the Python services. Build with --build-arg PACKAGE=phimai-api
# (also runs migrations), PACKAGE=phimai-worker, or PACKAGE=phimai-embedder with EXTRAS=model. Runtime image holds only the frozen venv,
# alembic.ini and migrations; no source tree, tests, build tools or uv. Runs as non-root.
ARG PYTHON_IMAGE=python:3.12-slim-bookworm

FROM ghcr.io/astral-sh/uv:0.13.9 AS uv

FROM ${PYTHON_IMAGE} AS build
ARG PACKAGE
ARG EXTRAS=""
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /src
COPY pyproject.toml uv.lock ./
COPY packages/backend/pyproject.toml packages/backend/
COPY apps/api/pyproject.toml apps/api/
COPY apps/worker/pyproject.toml apps/worker/
COPY apps/embedder/pyproject.toml apps/embedder/
RUN uv sync --frozen --no-dev --no-install-workspace --package "${PACKAGE}" \
      ${EXTRAS:+--extra "${EXTRAS}"}
COPY packages/backend packages/backend
COPY apps/api apps/api
COPY apps/worker apps/worker
COPY apps/embedder apps/embedder
RUN uv sync --frozen --no-dev --no-editable --package "${PACKAGE}" \
      ${EXTRAS:+--extra "${EXTRAS}"}

FROM ${PYTHON_IMAGE} AS runtime
# Apply published Debian security updates to base-image packages (image scan gate).
RUN apt-get update \
 && apt-get upgrade -y --no-install-recommends \
 && rm -rf /var/lib/apt/lists/*
RUN groupadd --system --gid 10001 phimai \
 && useradd --system --uid 10001 --gid phimai --no-create-home --shell /usr/sbin/nologin phimai
COPY --from=build /opt/venv /opt/venv
WORKDIR /app
COPY alembic.ini ./
COPY migrations ./migrations
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
USER 10001:10001
