from pydantic import BaseModel, Field

from app.common.schemas import AnyPassword, NewPassword, NormalizedEmail, PersonName, SixDigitCode


class RegisterRequest(BaseModel):
    email: NormalizedEmail
    password: NewPassword
    full_name: PersonName | None = None


class LoginRequest(BaseModel):
    email: NormalizedEmail
    password: AnyPassword


class RefreshRequest(BaseModel):
    refresh_token: str = Field(max_length=2048)


class TokenResponse(BaseModel):
    access_token: str
    # Single use: every /auth/refresh returns a new one, and the old one stops working.
    refresh_token: str
    token_type: str = "bearer"


class LogoutRequest(BaseModel):
    refresh_token: str = Field(max_length=2048)


class ForgotPasswordRequest(BaseModel):
    email: NormalizedEmail


class ResetPasswordRequest(BaseModel):
    email: NormalizedEmail
    code: SixDigitCode
    new_password: NewPassword


class VerifyEmailRequest(BaseModel):
    email: NormalizedEmail
    code: SixDigitCode


class ResendVerificationRequest(BaseModel):
    email: NormalizedEmail


class MessageResponse(BaseModel):
    message: str


class GoogleLoginRequest(BaseModel):
    """ID token the app received from Google after the user picked an account."""
    id_token: str = Field(min_length=10, max_length=4096)
