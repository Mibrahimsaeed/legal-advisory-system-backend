"""
Domain errors.

Services raise these; they know nothing about HTTP. One exception handler in
app/main.py turns them into JSON responses ({"detail": ...}) with the status
code below, and the chat WebSocket turns them into {"error": ...} frames.
"""


class AppError(Exception):
    status_code: int = 400
    default_detail: str = "Bad request"

    def __init__(self, detail: str | None = None):
        self.detail = detail or self.default_detail
        super().__init__(self.detail)

    @property
    def headers(self) -> dict[str, str]:
        """Extra HTTP response headers for this error."""
        return {}


class BadRequestError(AppError):
    status_code = 400
    default_detail = "Bad request"


class UnauthorizedError(AppError):
    status_code = 401
    default_detail = "Invalid credentials"

    @property
    def headers(self) -> dict[str, str]:
        return {"WWW-Authenticate": "Bearer"}


class PaymentRequiredError(AppError):
    status_code = 402
    default_detail = "Payment required"


class ForbiddenError(AppError):
    status_code = 403
    default_detail = "You don't have access to this resource"


class NotFoundError(AppError):
    status_code = 404
    default_detail = "Resource not found"


class ConflictError(AppError):
    status_code = 409
    default_detail = "Resource already exists"


class EmailTakenError(ConflictError):
    default_detail = "An account with this email already exists"


class PayloadTooLargeError(AppError):
    status_code = 413
    default_detail = "The request is too large"


class UnsupportedMediaTypeError(AppError):
    status_code = 415
    default_detail = "Unsupported file type"


class UnprocessableError(AppError):
    status_code = 422
    default_detail = "The request could not be processed"


class RateLimitedError(AppError):
    status_code = 429
    default_detail = "Too many requests. Please wait a moment and try again."

    def __init__(self, detail: str | None = None, retry_after: int = 60):
        super().__init__(detail)
        self.retry_after = retry_after

    @property
    def headers(self) -> dict[str, str]:
        return {"Retry-After": str(self.retry_after)}


class ServiceUnavailableError(AppError):
    status_code = 503
    default_detail = "This service is not available right now"


class InvalidCodeError(BadRequestError):
    default_detail = "Invalid or expired code"


class OcrUnavailableError(ServiceUnavailableError):
    default_detail = "Reading text from pictures isn't available on this server right now. Upload a PDF or Word file instead."
