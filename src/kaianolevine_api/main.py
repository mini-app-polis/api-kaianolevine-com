from __future__ import annotations

import asyncio
import contextlib
import os
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from mini_app_polis.environment import log_settings
from mini_app_polis.logger import (
    LOG_FAILURE,
    LOG_START,
    LOG_WARNING,
    get_logger,
    with_log_prefix,
)
from mini_app_polis.request_metrics import RequestMetricsMiddleware
from mini_app_polis.sentry import init_sentry
from sentry_sdk.integrations.fastapi import FastApiIntegration

from . import idle
from .config import get_settings
from .retrieval.wcs import auto_refresh
from .routers import (
    booking,
    catalog,
    contact,
    deejay_runs,
    discord_interactions,
    discovery,
    evaluations,
    flags,
    github_status,
    identity_debug,
    ingest,
    library,
    library_duplicates,
    library_reconcile,
    library_unidentified,
    live_plays,
    notifications,
    pages,
    pipeline,
    resume,
    reviews,
    secrets,
    sets,
    signals,
    spotify,
    spotify_reauth,
    standards,
    stats,
    swingstation,
    tasks,
    tidal,
    tidal_auth,
    tracks,
    transcription_runs,
    venues,
    wcs_admin,
    wcs_auth,
    wcs_notes,
    wcs_qa,
    wcs_sources,
    wcs_wiki,
)
from .schemas import ErrorDetail, ErrorEnvelope

# activity is imported for its side effect as well as its middleware:
# importing it is what registers the SQLAlchemy listeners that tally
# data changes.
from .services import activity, cloudwatch, discord, discord_outbox, github_dashboard
from .version import package_version

logger = get_logger()

METRICS_ROUTES = (
    "/v1/standards/catalog",
    "/v1/evaluations",
)
"""Route templates that get their own Latency series in CloudWatch.

Each is a billed metric. The evaluator's two calls, to find which one its run
time is going to: the catalog it fetches at the start of every run, and the
finding write. Must match the routes infra's CloudWatch dashboard
charts.
"""


#: The share of production requests traced to Sentry. Every query in a traced
#: request is a span, and the fleet's Sentry plan holds 5M spans a month across
#: both APIs: at every request they used it up in ten days. Errors are reported
#: whatever this is.
PRODUCTION_TRACES_SAMPLE_RATE = 0.1


def traces_sample_rate(environment: str) -> float:
    """How many requests are traced: a sample in production, none elsewhere,
    where the test suites would spend the quota."""
    return PRODUCTION_TRACES_SAMPLE_RATE if environment.lower() == "production" else 0.0


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize and tear down process-level app resources."""
    settings = get_settings()
    # An empty DSN in production logs an ERROR rather than passing silently
    # (CD-038).
    sentry_on = init_sentry(
        "api-kaianolevine-com",
        dsn_var="SENTRY_DSN_APIS",
        dsn=settings.SENTRY_DSN_APIS or "",
        integrations=[FastApiIntegration()],
        traces_sample_rate=traces_sample_rate(settings.ENVIRONMENT),
    )
    logger.info(
        with_log_prefix(
            LOG_START,
            f"kaianolevine-api starting (env={settings.ENVIRONMENT}, "
            f"sentry={'on' if sentry_on else 'off'}, "
            f"sleep_when_idle={'on' if idle.enabled(settings) else 'off'})",
        )
    )
    # One line per setting; a value only for names on SETTINGS_ALLOWLIST.
    log_settings(settings)
    await _reconcile_identity_registry()
    # Before /health answers, so no visitor meets an empty status snapshot.
    await github_dashboard.warm(settings)
    github_refresh = asyncio.create_task(github_dashboard.refresh_loop(settings))
    reminders = _start_spotify_token_reminders(settings)
    # Sends what the notification routes kept, including what a stopped
    # process left in the outbox.
    outbox = discord_outbox.start(settings)
    # Picks up any content a stopped process left unembedded.
    auto_refresh.request_refresh(settings)

    yield
    await auto_refresh.stop()
    github_refresh.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await github_refresh
    outbox.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await outbox
    if reminders is not None:
        reminders.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await reminders
    logger.info(with_log_prefix(LOG_WARNING, "kaianolevine-api shutting down"))


def _start_spotify_token_reminders(settings: Any) -> asyncio.Task[None] | None:
    """Start the hourly Spotify token check, when it is configured.

    In-process rather than an EventBridge schedule: calling this API from
    EventBridge needs a machine key in a Connection, which Terraform would
    hold in state. Every process may run it; spotify_token_reminders keeps
    each reminder to one message.
    """
    from mini_app_polis.environment import api_base_url

    from .services import spotify_token

    if not (settings.DOPPLER_SPOTIFY_WRITE_TOKEN and api_base_url()):
        return None
    return asyncio.create_task(spotify_token.reminder_loop(settings))


async def _reconcile_identity_registry() -> None:
    """Apply the declared machine principals (identity_registry.MACHINES).

    Runs on every boot so a deploy is what applies a declaration change.
    Failures never propagate: reconciliation must not take the service down,
    and failing to grant is already fail-closed — an ungranted principal is
    denied by the ordinary authorization path, not let through. Failing to
    revoke is not, so a failure is reported to Sentry and Discord rather than
    only logged.
    """
    try:
        from sqlalchemy.ext.asyncio import async_sessionmaker

        from .database import get_engine
        from .identity_registry import reconcile

        maker = async_sessionmaker(get_engine(), expire_on_commit=False)
        async with maker() as session:
            result = await reconcile(session)
        if any(result.values()):
            logger.info(
                with_log_prefix(
                    LOG_START,
                    "identity registry reconciled "
                    f"created={result['created']} granted={result['granted']} "
                    f"revoked={result['revoked']}",
                )
            )
    except Exception as exc:  # noqa: BLE001 - see docstring
        logger.error(
            with_log_prefix(
                LOG_FAILURE, f"identity registry reconciliation failed: {exc!r}"
            )
        )
        # The docstring's fail-closed argument holds for grants and not for
        # revocations: reconcile also deletes stale role rows, so a failure
        # here leaves a decommissioned machine holding its scopes while the
        # deploy reports success. Sentry is initialised with the FastAPI
        # integration only, so a warning-level log here was a breadcrumb
        # attached to nothing.
        with contextlib.suppress(Exception):
            # Same rule as the middleware: the type and a Sentry id, never
            # the exception's message. A DBAPI error raised in here renders
            # its statement and the driver's own text, and this is a chat
            # channel. _fault_detail does the capture, so the explicit one
            # above is folded into it.
            detail = activity._fault_detail(exc)
            await discord.send_message(
                settings=get_settings(),
                channel=discord.CHANNEL_ERRORS,
                context="boot",
                payload={
                    "embeds": [
                        {
                            "title": (
                                f"{discord.environment_prefix()}"
                                "identity reconcile failed"
                            ),
                            "color": 0xDA3633,
                            "description": (
                                "Declared machine principals were not applied at "
                                f"boot: `{detail}`. Any role revocation in this "
                                "deploy did not take effect."
                            ),
                            "footer": {
                                "text": (
                                    "api-kaianolevine-com · "
                                    f"{get_settings().ENVIRONMENT}"
                                )
                            },
                        }
                    ]
                },
            )


def _build_app() -> FastAPI:
    settings = get_settings()

    app = FastAPI(
        title="kaianolevine-api", version=package_version(), lifespan=lifespan
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["*"],
    )

    # Added after CORS, so it wraps it: this needs to see the status that
    # actually went on the wire, and to be inside the server-error handler
    # below so an unhandled exception reaches it as a raise.
    app.middleware("http")(activity.activity_middleware)

    # Every request tells the background work the service is in use, so it
    # holds off only while nobody is (idle.py).
    app.add_middleware(idle.ActivityMiddleware)

    # Outermost, so its clock covers everything the client waits for, CORS
    # and the activity middleware included. Records nothing outside
    # production (the cloudwatch_metrics gate). Liveness and version are
    # polled by uptime monitors and would swamp the latency percentiles.
    app.add_middleware(
        RequestMetricsMiddleware,
        service="api-kaianolevine-com",
        client_factory=lambda: cloudwatch.client_factory(settings),
        exclude_paths=["/health", "/version"],
        routes=METRICS_ROUTES,
    )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        _: Request, exc: RequestValidationError
    ) -> JSONResponse:
        """Render request validation failures as the standard error envelope."""
        errors = exc.errors()
        first = errors[0] if errors else {}
        loc = first.get("loc")
        msg = first.get("msg", "validation error")
        return JSONResponse(
            status_code=422,
            content=ErrorEnvelope(
                error=ErrorDetail(
                    code="validation_error",
                    message=f"Validation error at {loc}: {msg}",
                    details=[
                        {
                            "loc": str(e.get("loc")),
                            "msg": e.get("msg"),
                            "type": e.get("type"),
                        }
                        for e in errors
                    ],
                )
            ).model_dump(),
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(_: Request, exc: Exception) -> JSONResponse:
        """Render unhandled exceptions as a generic internal error envelope."""
        if isinstance(exc, HTTPException):
            detail: Any = exc.detail
            if isinstance(detail, dict) and "code" in detail and "message" in detail:
                payload = ErrorEnvelope(
                    error=ErrorDetail(
                        code=detail["code"],
                        message=detail["message"],
                        details=detail.get("details"),
                    )
                ).model_dump()
            else:
                payload = ErrorEnvelope(
                    error=ErrorDetail(code="http_error", message=str(exc.detail))
                ).model_dump()
            return JSONResponse(status_code=exc.status_code, content=payload)

        logger.exception(
            with_log_prefix(LOG_FAILURE, f"unhandled exception: {type(exc).__name__}")
        )
        return JSONResponse(
            status_code=500,
            content=ErrorEnvelope(
                error=ErrorDetail(
                    code="internal_error", message="Unhandled server error"
                )
            ).model_dump(),
        )

    # HTTPException handler needs to be imported after ErrorEnvelope exists.
    @app.exception_handler(HTTPException)
    async def http_exception_handler(_: Request, exc: HTTPException) -> JSONResponse:
        """Render HTTPException responses using the standard error envelope."""
        detail: Any = exc.detail
        if isinstance(detail, dict) and "code" in detail and "message" in detail:
            payload = ErrorEnvelope(
                error=ErrorDetail(
                    code=detail["code"],
                    message=detail["message"],
                    details=detail.get("details"),
                )
            ).model_dump()
        else:
            payload = ErrorEnvelope(
                error=ErrorDetail(code="http_error", message=str(exc.detail))
            ).model_dump()
        return JSONResponse(status_code=exc.status_code, content=payload)

    # Routers (versioned under /v1)
    app.include_router(sets.router, prefix="/v1", tags=["sets"])
    app.include_router(tracks.router, prefix="/v1", tags=["tracks"])
    app.include_router(library.router, prefix="/v1", tags=["catalog"])
    app.include_router(library_duplicates.router, prefix="/v1", tags=["catalog"])
    app.include_router(library_reconcile.router, prefix="/v1", tags=["catalog"])
    app.include_router(library_unidentified.router, prefix="/v1", tags=["catalog"])
    app.include_router(catalog.router, prefix="/v1", tags=["catalog"])
    app.include_router(evaluations.router, prefix="/v1", tags=["evaluations"])
    app.include_router(deejay_runs.router, prefix="/v1", tags=["deejay"])
    app.include_router(transcription_runs.router, prefix="/v1", tags=["transcription"])
    app.include_router(tasks.router, prefix="/v1", tags=["tasks"])
    app.include_router(reviews.router, prefix="/v1", tags=["reviews"])
    app.include_router(secrets.router, prefix="/v1", tags=["secrets"])
    app.include_router(flags.router, prefix="/v1", tags=["flags"])
    app.include_router(github_status.router, prefix="/v1", tags=["github"])
    app.include_router(pipeline.router, prefix="/v1", tags=["pipeline"])
    app.include_router(identity_debug.router, prefix="/v1", tags=["identity"])
    app.include_router(standards.router, prefix="/v1", tags=["standards"])
    app.include_router(stats.router, prefix="/v1", tags=["stats"])
    app.include_router(spotify.router, prefix="/v1", tags=["spotify"])
    app.include_router(spotify_reauth.router, prefix="/v1", tags=["spotify"])
    app.include_router(tidal.router, prefix="/v1", tags=["tidal"])
    app.include_router(swingstation.router, prefix="/v1", tags=["swingstation"])
    app.include_router(venues.router, prefix="/v1", tags=["sets"])
    app.include_router(discovery.router, prefix="/v1", tags=["discovery"])
    app.include_router(booking.router, prefix="/v1", tags=["booking"])
    app.include_router(pages.router, prefix="/v1", tags=["pages"])
    app.include_router(tidal_auth.router, prefix="/v1", tags=["tidal"])
    app.include_router(ingest.router, prefix="/v1", tags=["ingest"])
    app.include_router(live_plays.router, prefix="/v1", tags=["live-plays"])
    app.include_router(notifications.router, prefix="/v1", tags=["notifications"])
    app.include_router(signals.router, prefix="/v1", tags=["signals"])
    app.include_router(contact.router, prefix="/v1", tags=["contact"])
    app.include_router(discord_interactions.router, prefix="/v1", tags=["discord"])
    app.include_router(resume.router, prefix="/v1", tags=["resume"])
    app.include_router(wcs_notes.router, prefix="/v1", tags=["wcs"])
    app.include_router(wcs_sources.router, prefix="/v1", tags=["wcs"])
    app.include_router(wcs_wiki.router, prefix="/v1", tags=["wcs"])
    app.include_router(wcs_auth.router, prefix="/v1", tags=["wcs"])
    app.include_router(wcs_qa.router, prefix="/v1", tags=["wcs"])
    app.include_router(wcs_admin.router, prefix="/v1", tags=["wcs-admin"])

    return app


app = _build_app()


@app.get(
    "/health",
    tags=["meta"],
    summary="Liveness probe",
    description=(
        "Returns {'status': 'ok'} with no auth and no database queries. "
        "Intentionally public — used by load balancers and uptime monitors."
    ),
    response_model=dict,
)
async def health() -> dict:
    """Liveness probe. Intentionally public — no auth, no DB access."""
    return {"status": "ok"}


@app.get(
    "/version",
    tags=["meta"],
    summary="API version",
    description=(
        "Returns the currently deployed package version and the commit it was "
        "built from. Intentionally public and unversioned: the endpoint "
        "reports which API version is running, so it must be reachable at a "
        "stable version-independent path with no auth."
    ),
    response_model=dict,
)
async def version() -> dict:
    """Return the deployed package version and commit. Intentionally public.

    ``version`` is what the pipeline's verify stage reads. ``commit`` is
    SOURCE_COMMIT, the commit the pipeline built the image from; it is null
    for an image built outside the pipeline and for local runs.
    """
    return {
        "version": app.version,
        "commit": os.environ.get("SOURCE_COMMIT") or None,
    }


@app.get(
    "/",
    include_in_schema=False,
    summary="Root redirect to interactive docs",
    description=(
        "Redirects to /docs (Swagger UI). Intentionally public — the "
        "redirect target is itself publicly browsable documentation."
    ),
    response_model=None,
)
async def root() -> RedirectResponse:
    """Redirect to the Swagger UI at /docs. Intentionally public."""
    return RedirectResponse(url="/docs")
