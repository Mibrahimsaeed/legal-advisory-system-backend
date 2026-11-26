"""
Security headers on every HTTP response.

This is a JSON API, so the Content-Security-Policy forbids everything; the
interactive docs pages (development only) are left out because they need
scripts. Responses from /auth and /users (tokens, profiles) are never cached.
"""

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

from config.settings import get_settings

_DOCS_PATHS = ("/docs", "/redoc", "/openapi.json")
_NO_STORE_PREFIXES = ("/auth", "/users", "/admin", "/billing", "/usage")


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        path = request.url.path
        headers = response.headers
        # Prevent this API from being embedded in an <iframe> (clickjacking protection)
        headers["X-Frame-Options"] = "DENY"
        # Prevent browsers from guessing (sniffing) content types
        headers["X-Content-Type-Options"] = "nosniff"
        headers["Referrer-Policy"] = "no-referrer"
        headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
        headers["Cross-Origin-Opener-Policy"] = "same-origin"
        if not path.startswith(_DOCS_PATHS):
            headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
        if not get_settings().is_development:
            # Browsers only honour this over HTTPS, which production always is.
            headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        if path.startswith(_NO_STORE_PREFIXES):
            headers["Cache-Control"] = "no-store"
        return response
