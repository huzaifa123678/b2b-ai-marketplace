"""FastAPI application entrypoint."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, suppress
import logging
import time

from fastapi import FastAPI, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.logging_config import (
    configure_logging,
    log_structured_event,
    sanitize_access_path,
)
from app.core.rate_limit import cleanup_expired_rate_limit_events, upload_concurrency_limiter
from app.core.validation import sanitize_validation_errors
from app.services.marketplace_service import reconcile_orphaned_upload_files

configure_logging()
logger = logging.getLogger("app")
access_logger = logging.getLogger("app.access")
settings = get_settings()


async def _rate_limit_cleanup_loop(interval_seconds: int) -> None:
    """Independently scheduled bounded cleanup loop for expired rate-limit rows and orphan uploads."""
    while True:
        await asyncio.sleep(interval_seconds)
        await run_in_threadpool(cleanup_expired_rate_limit_events)
        await run_in_threadpool(reconcile_orphaned_upload_files)


@asynccontextmanager
async def _lifespan(_application: FastAPI) -> AsyncGenerator[None, None]:
    # Re-apply filter installation after Uvicorn/ASGI server initializes its handlers.
    configure_logging()
    cleanup_task: asyncio.Task[None] | None = None
    interval = get_settings().RATE_LIMIT_CLEANUP_INTERVAL_SECONDS
    if interval > 0:
        cleanup_task = asyncio.create_task(_rate_limit_cleanup_loop(interval))
    try:
        yield
    finally:
        if cleanup_task is not None:
            cleanup_task.cancel()
            with suppress(asyncio.CancelledError):
                await cleanup_task
        upload_concurrency_limiter.close_liveness_connection(force=False)


def create_app() -> FastAPI:
    app_settings = get_settings()
    is_production = app_settings.is_production
    api_prefix = app_settings.API_V1_PREFIX.rstrip("/")
    sensitive_prefixes = (
        f"{api_prefix}/auth",
        f"{api_prefix}/buyer",
        f"{api_prefix}/supplier",
        f"{api_prefix}/admin",
    )
    application = FastAPI(
        title=app_settings.APP_NAME,
        version="0.1.0",
        description="AI-Powered B2B E-Commerce & Supplier Marketplace API",
        docs_url=None if is_production else "/docs",
        redoc_url=None if is_production else "/redoc",
        openapi_url=None if is_production else "/openapi.json",
        lifespan=_lifespan,
    )

    @application.middleware("http")
    async def security_headers_middleware(
        request: Request,
        call_next,
    ) -> Response:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Permissions-Policy",
            "camera=(), microphone=(), geolocation=()",
        )
        # Apply strict API CSP everywhere except interactive dev OpenAPI docs
        path = request.url.path
        if is_production or path not in ("/docs", "/redoc", "/docs/oauth2-redirect"):
            response.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'none'; frame-ancestors 'none'",
            )
        if any(path == prefix or path.startswith(f"{prefix}/") for prefix in sensitive_prefixes):
            response.headers.setdefault("Cache-Control", "no-store")
            response.headers.setdefault("Pragma", "no-cache")
        if is_production and app_settings.ENABLE_HSTS:
            response.headers.setdefault(
                "Strict-Transport-Security",
                "max-age=31536000; includeSubDomains",
            )
        return response

    @application.middleware("http")
    async def structured_access_log_middleware(
        request: Request,
        call_next,
    ) -> Response:
        start = time.perf_counter()
        status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        finally:
            duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
            # Log ONLY method, sanitized query-free path, status_code, and timing.
            # Never log query strings, headers, or request/response bodies.
            log_structured_event(
                access_logger,
                logging.INFO,
                "http_request",
                method=request.method,
                path=sanitize_access_path(request.url.path),
                status_code=status_code,
                duration_ms=duration_ms,
            )

    @application.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        sanitized = sanitize_validation_errors(exc.errors())
        failed_fields = [".".join(str(part) for part in item["loc"]) for item in sanitized]
        route = request.scope.get("route")
        route_template = getattr(route, "path", "<unmatched>")
        log_structured_event(
            logger,
            logging.WARNING,
            "request_validation_failed",
            method=request.method,
            route=route_template,
            fields=failed_fields,
        )
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"detail": sanitized},
        )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
        expose_headers=["X-Total-Count", "Retry-After"],
    )

    application.include_router(api_router, prefix=app_settings.API_V1_PREFIX)

    @application.get("/", tags=["Root"])
    def root() -> dict[str, str]:
        return {
            "service": app_settings.APP_NAME,
            "stage": "4",
            "api_prefix": app_settings.API_V1_PREFIX,
        }

    return application


app = create_app()
