"""FastAPI application factory. Run with: uvicorn --factory phimai_api.main:create_app"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from phimai import __version__
from phimai.core.config import Environment, PaymentMode, Settings, get_settings
from phimai.core.logging import configure_logging
from phimai.observability.redaction import redact
from phimai_api.dependencies import AppContainer, build_container
from phimai_api.errors import install_error_handlers
from phimai_api.middleware import (
    REQUEST_ID_HEADER,
    RequestContextMiddleware,
    SecurityHeadersMiddleware,
)
from phimai_api.routes import credits, health, me, meta, payments, projects, runs

ContainerFactory = Callable[[Settings], AppContainer]


def create_app(
    settings: Settings | None = None,
    container_factory: ContainerFactory = build_container,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level.value, redact)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        container = container_factory(settings)
        app.state.container = container
        try:
            yield
        finally:
            await container.aclose()

    docs = settings.api_docs_enabled
    app = FastAPI(
        title="PhimAI API",
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs" if docs else None,
        redoc_url=None,
        openapi_url="/openapi.json" if docs else None,
    )

    install_error_handlers(app)
    # Order: last added runs first. Request ID must wrap everything, including CORS preflight.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_allowed_origins),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Idempotency-Key",
            "Last-Event-ID",
            REQUEST_ID_HEADER,
        ],
        expose_headers=[REQUEST_ID_HEADER],
        max_age=600,
    )
    app.add_middleware(SecurityHeadersMiddleware, hsts=settings.is_production)
    app.add_middleware(RequestContextMiddleware)

    app.include_router(health.router)
    v1 = APIRouter(prefix="/v1")
    v1.include_router(meta.router)
    v1.include_router(me.router)
    v1.include_router(projects.router)
    v1.include_router(payments.router)
    v1.include_router(credits.router)
    v1.include_router(runs.router)
    # Local and test only: pay your own mock orders. Settings already refuse mock payments in
    # production; this keeps the route out of every other environment as well.
    if settings.env in {Environment.LOCAL, Environment.TEST} and (
        settings.payment_mode is PaymentMode.MOCK
    ):
        v1.include_router(payments.mock_router)
    app.include_router(v1)
    return app
