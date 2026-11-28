from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import google, service, sessions
from app.auth.schemas import (
    ForgotPasswordRequest,
    GoogleLoginRequest,
    LoginRequest,
    LogoutRequest,
    MessageResponse,
    RefreshRequest,
    RegisterRequest,
    ResendVerificationRequest,
    ResetPasswordRequest,
    TokenResponse,
    VerifyEmailRequest,
)
from app.common.rate_limiter import enforce
from app.common.request_info import client_ip
from app.dependencies import get_current_user, get_db
from app.users.models import User
from app.users.schemas import UserProfile

router = APIRouter()


@router.post("/register", response_model=UserProfile, status_code=status.HTTP_201_CREATED)
async def register(payload: RegisterRequest, request: Request, db: AsyncSession = Depends(get_db)):
    """Step 1 of sign up. Emails a 6-digit code; the account can't log in until
    it is confirmed with /auth/verify-email."""
    await enforce("register:ip", client_ip(request))
    return await service.register_user(db, payload.email, payload.password, payload.full_name)


@router.post("/verify-email", response_model=TokenResponse)
async def verify_email(payload: VerifyEmailRequest, request: Request, db: AsyncSession = Depends(get_db)):
    """Step 2 of sign up: the code from the email. Verifies the account and logs in."""
    await enforce("code_check:ip", client_ip(request))
    await enforce("code_check:email", payload.email)
    return await service.verify_email(db, payload.email, payload.code)


@router.post("/resend-verification", response_model=MessageResponse)
async def resend_verification(payload: ResendVerificationRequest, request: Request, db: AsyncSession = Depends(get_db)):
    """Email a new sign-up code (at most one a minute). Same answer whatever the email."""
    await enforce("email_code:ip", client_ip(request))
    await enforce("email_code:email", payload.email)
    await service.resend_verification(db, payload.email)
    return MessageResponse(message="If this account still needs verifying, a new code has been sent.")


@router.post("/login", response_model=TokenResponse)
async def login(payload: LoginRequest, request: Request, db: AsyncSession = Depends(get_db)):
    await enforce("login:ip", client_ip(request))
    await enforce("login:email", payload.email)
    user = await service.authenticate_user(db, payload.email, payload.password)
    return await sessions.issue_tokens(db, user)


@router.post("/refresh", response_model=TokenResponse)
async def refresh(payload: RefreshRequest, request: Request, db: AsyncSession = Depends(get_db)):
    """New token pair. The refresh token sent is used up: store the new one."""
    await enforce("refresh:ip", client_ip(request))
    return await sessions.refresh_session(db, payload.refresh_token)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(payload: LogoutRequest, db: AsyncSession = Depends(get_db)):
    """End this session (the refresh token and every token rotated from it)."""
    await sessions.logout(db, payload.refresh_token)
    return None


@router.post("/logout-all", status_code=status.HTTP_204_NO_CONTENT)
async def logout_everywhere(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """End every session of this account, on every device."""
    await sessions.end_all_sessions(db, user)
    await db.commit()
    return None


@router.post("/forgot-password", response_model=MessageResponse)
async def forgot_password(payload: ForgotPasswordRequest, request: Request, db: AsyncSession = Depends(get_db)):
    """Email a 6-digit reset code. Same answer whether or not the email exists."""
    await enforce("email_code:ip", client_ip(request))
    await enforce("email_code:email", payload.email)
    await service.request_password_reset(db, payload.email)
    return MessageResponse(message="If an account exists for this email, a reset code has been sent.")


@router.post("/reset-password", response_model=MessageResponse)
async def reset_password(payload: ResetPasswordRequest, request: Request, db: AsyncSession = Depends(get_db)):
    await enforce("code_check:ip", client_ip(request))
    await enforce("code_check:email", payload.email)
    await service.reset_password(db, payload.email, payload.code, payload.new_password)
    return MessageResponse(message="Your password has been changed. Please log in.")


@router.post("/google", response_model=TokenResponse)
async def login_with_google(payload: GoogleLoginRequest, request: Request, db: AsyncSession = Depends(get_db)):
    """Continue with Google: works for both sign up and log in."""
    await enforce("google:ip", client_ip(request))
    return await google.login_with_google(db, payload.id_token)
