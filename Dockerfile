# syntax=docker/dockerfile:1

# One image for the API (the default command) and the worker (translate-pdf-worker).

FROM python:3.15-slim@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a AS build

# psycopg2 is compiled against the system's PostgreSQL client library. uv gets the SDK
# with git.
RUN apt-get update \
  && apt-get install --yes --no-install-recommends gcc git libc6-dev libpq-dev \
  && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.13.17@sha256:8378047194bd6f361220fb1a9af9cebb3f348ae967f2c7d5997d47fc3dd64fe9 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
  UV_LINK_MODE=copy \
  UV_NO_CACHE=1 \
  UV_PYTHON_DOWNLOADS=never

WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --locked --no-dev --no-install-project
COPY src src
RUN uv sync --locked --no-dev --no-editable

# Stable builds use the locked SDK. Beta builds install the same wheel tested by CI.
ARG BETA_SDK=false
RUN --mount=type=bind,target=/context \
    if [ "$BETA_SDK" = true ]; then \
      uv pip install --no-deps --reinstall /context/dist/sdk/translate_pdf-*.whl && uv pip check; \
    fi


FROM python:3.15-slim@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a

RUN apt-get update \
  && apt-get install --yes --no-install-recommends libpq5 \
  && rm -rf /var/lib/apt/lists/* \
  && useradd --uid 10001 --user-group --no-create-home --shell /usr/sbin/nologin app
COPY --from=build /app/.venv /app/.venv

ENV PATH=/app/.venv/bin:$PATH \
  PYTHONDONTWRITEBYTECODE=1 \
  PYTHONUNBUFFERED=1 \
  SERVER_HOST=0.0.0.0

# The image works with a read-only root filesystem. Only /tmp must be writable. It holds
# PDFs on their way in and out, so mount a disk there rather than a tmpfs.
USER 10001:10001
WORKDIR /app
EXPOSE 8000
CMD ["translate-pdf-api"]
