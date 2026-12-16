# The API's image. The canonical pipeline's build stage builds and tests it
# from here, and Railway builds the same commit from here when the pipeline
# deploys it (.railway/railway.ts), so the base image, interpreter patch and
# system packages are recorded in the repo instead of inferred by the builder
# at build time (CD-021).
#
# Base images are pinned by digest (CD-022) — the same python and uv digests
# as db-ops. To move to a newer patch, look up the tag's current digest and
# replace it here, in a commit of its own.
#
# The start command is the image's CMD, and only here: .railway/railway.ts,
# which declares the rest of the service's settings, deliberately does not
# repeat it (CD-017 accepts either, not both). It is wrapped in /bin/sh -c
# for the `&&` and $PORT.
#
# MALLOC_ARENA_MAX caps glibc's per-thread malloc arenas. Work handed to
# threads (boto3, asyncio.to_thread) gets an arena of its own that keeps what
# it freed, so the process's memory, which Railway bills by the minute, can
# keep growing between deploys; two shared arenas let freed memory be reused.

# The base image comes through mirror.gcr.io, Google's public copy of Docker
# Hub: the same image at the same digest, without Docker Hub's limits on the
# shared CI runners, which have refused anonymous pulls outright.
FROM mirror.gcr.io/library/python:3.14-slim-bookworm@sha256:3fe1a0b6c2d6b2ebb572906cdabeca75aeb558c0c17db5ffefbcf8094871c32b

COPY --from=ghcr.io/astral-sh/uv:0.13.5@sha256:32a7bb39b496babbd997b0a39a4d66c126bdaf5661b302bf6f06abda8deca6ff /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PYTHONUNBUFFERED=1 \
    MALLOC_ARENA_MAX=2 \
    PATH="/app/.venv/bin:${PATH}"

# Dependencies first, so a code-only change reuses this layer. The version
# file is copied early because hatchling reads the version from it.
COPY pyproject.toml uv.lock ./
COPY src/kaianolevine_api/_version.py src/kaianolevine_api/_version.py
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
COPY scripts ./scripts
COPY migrations ./migrations
RUN uv sync --locked --no-dev

# The commit the image is built from, which GET /version reports: the
# pipeline's build stage passes it as a build argument, and its deploy stage
# sets it on the Railway service, which passes a service variable to the ARG
# of its name. Empty outside a pipeline build. After the layers above, so a
# new commit reuses them.
ARG SOURCE_COMMIT=""
ENV SOURCE_COMMIT=${SOURCE_COMMIT}

# CD-023: the final stage runs unprivileged. Writes nothing to disk outside /tmp.
RUN useradd --system --uid 10001 --no-create-home --home-dir /app kaianolevine-api
USER kaianolevine-api

CMD ["/bin/sh", "-c", "python scripts/apply_migrations.py && exec uvicorn src.kaianolevine_api.main:app --host 0.0.0.0 --port ${PORT:-8080}"]
