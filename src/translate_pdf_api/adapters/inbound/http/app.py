"""The FastAPI application."""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager

from fastapi import FastAPI

from .middleware import BodyLimitMiddleware, SecurityHeadersMiddleware
from .problems import install_problem_handlers
from .routers import (
    account,
    editing,
    files,
    folders,
    glossary,
    llm,
    runs,
    service,
    text_extractions,
    token_usage,
    tools,
)

API_PREFIX = "/v1"
# These take files, and measure them on their own.
_FILE_PATHS = {f"{API_PREFIX}{path}" for path in ("/files", *tools.PATHS)}


def create_app(
    lifespan: Callable[[FastAPI], AbstractAsyncContextManager[None]] | None = None,
) -> FastAPI:
    """Create the application. The lifespan sets ``app.state.services``."""
    app = FastAPI(
        title="Translate PDF API",
        lifespan=lifespan,
        # openapi/openapi.yaml is the documentation; this would be a second one.
        openapi_url=None,
        separate_input_output_schemas=False,
        # A trailing slash is a different path, not a reason to redirect.
        redirect_slashes=False,
    )
    for router in (
        account.router,
        token_usage.router,
        llm.router,
        files.router,
        folders.router,
        runs.router,
        editing.router,
        text_extractions.router,
        glossary.router,
        tools.router,
        service.router,
    ):
        app.include_router(router, prefix=API_PREFIX)
    install_problem_handlers(app)
    app.add_middleware(BodyLimitMiddleware, unlimited_paths=_FILE_PATHS)
    app.add_middleware(SecurityHeadersMiddleware)
    return app
