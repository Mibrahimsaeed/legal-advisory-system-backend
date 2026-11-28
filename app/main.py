from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.common.exceptions import AppError
from config.logging import configure_logging, get_logger
from config.settings import get_settings

settings = get_settings()
configure_logging()
logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    from app.common.email_client import get_mailer

    mailer = get_mailer()
    if mailer.name == "console" and not settings.is_development:
        logger.warning("no_email_service_configured", detail="codes are not delivered; set BREVO_API_KEY or SMTP_*")
    logger.info("app_starting", env=settings.app_env, mailer=mailer.name)
    yield
    logger.info("app_shutting_down")


def create_app() -> FastAPI:
    """
    Application factory. Keeping this as a function (rather than a bare
    module-level `app = FastAPI()`) makes it easy to spin up separate
    app instances for tests with different settings/overrides.
    """
    app = FastAPI(
        title=settings.app_name,
        debug=settings.debug and settings.is_development,
        lifespan=lifespan,
        # Interactive docs only in development.
        docs_url="/docs" if settings.is_development else None,
        redoc_url="/redoc" if settings.is_development else None,
        openapi_url="/openapi.json" if settings.is_development else None,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        # Auth uses Bearer headers, not cookies, so credentialed CORS is not needed.
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )

    from app.common.request_logging import RequestLoggingMiddleware
    from app.common.security import SecurityHeadersMiddleware

    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(RequestLoggingMiddleware)

    @app.exception_handler(AppError)
    async def app_error_handler(request: Request, exc: AppError):
        headers = {}
        if exc.status_code == 401:
            headers["WWW-Authenticate"] = "Bearer"
        retry_after = getattr(exc, "retry_after", None)
        if retry_after:
            headers["Retry-After"] = str(retry_after)
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail}, headers=headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError):
        # Same shape as FastAPI's default, minus the echoed input (it may hold passwords).
        errors = [{k: v for k, v in e.items() if k not in ("input", "ctx", "url")} for e in exc.errors()]
        return JSONResponse(status_code=422, content={"detail": errors})

    # Global catch-all error handler: unexpected crashes return a clean,
    # generic 500 instead of leaking stack traces / internals to callers.
    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception):
        logger.error(
            "unhandled_exception",
            path=request.url.path,
            method=request.method,
            error_type=type(exc).__name__,
            error=str(exc)[:500],
        )
        return JSONResponse(
            status_code=500,
            content={"detail": "An internal server error occurred. Please try again later."},
        )

    register_routers(app)

    @app.get("/health", tags=["system"])
    async def health_check():
        return {"status": "ok"}

    return app


def register_routers(app: FastAPI) -> None:
    """
    Central place to register all feature routers.
    """
    from app.admin.router import router as admin_router
    from app.auth.router import router as auth_router
    from app.billing.router import router as billing_router, usage_router
    from app.chat.router import router as chat_router
    from app.conversations.router import router as conversations_router
    from app.documents.router import router as documents_router
    from app.generated_docs.router import router as generated_docs_router
    from app.rag.router import router as rag_router
    from app.users.router import router as users_router

    app.include_router(auth_router, prefix="/auth", tags=["auth"])
    app.include_router(users_router, prefix="/users", tags=["users"])
    app.include_router(conversations_router, prefix="/conversations", tags=["conversations"])
    app.include_router(generated_docs_router, prefix="/documents/generated", tags=["generated documents"])
    app.include_router(documents_router, prefix="/documents", tags=["documents"])
    app.include_router(chat_router, prefix="/chat", tags=["chat"])
    app.include_router(admin_router, prefix="/admin", tags=["admin"])
    app.include_router(rag_router, prefix="/admin/rag", tags=["admin"])
    app.include_router(billing_router, prefix="/billing", tags=["billing"])
    app.include_router(usage_router, prefix="/usage", tags=["usage"])


app = create_app()
