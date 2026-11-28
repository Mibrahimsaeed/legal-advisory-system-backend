from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.common.rate_limiter import enforce
from app.common.request_info import client_ip
from app.dependencies import get_current_user, get_db
from app.users import service
from app.users.models import User
from app.users.schemas import (
    ChangeEmailRequest,
    ChangePasswordRequest,
    ConfirmDeleteAccountRequest,
    ConfirmEmailChangeRequest,
    DeleteAccountRequest,
    MessageResponse,
    UserProfile,
    UserUpdate,
)

router = APIRouter()


@router.get("/me", response_model=UserProfile)
async def get_my_profile(user: User = Depends(get_current_user)):
    return user


@router.patch("/me", response_model=UserProfile)
async def update_my_profile(
    payload: UserUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await service.update_user_profile(db, user, payload.full_name)


@router.post("/me/delete", response_model=MessageResponse)
async def request_account_deletion(
    payload: DeleteAccountRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Delete account, step 1: check the email and password again, then email a
    6-digit code to the account's address."""
    await enforce("email_code:ip", client_ip(request))
    await enforce("email_code:email", user.email)
    await service.request_account_deletion(db, user, payload.email, payload.password)
    return MessageResponse(message=f"We sent a 6-digit code to {user.email}. Enter it to delete your account.")


@router.delete("/me", status_code=status.HTTP_204_NO_CONTENT)
async def delete_my_account(
    payload: ConfirmDeleteAccountRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Delete account, step 2: the 6-digit code from the email. The account is
    closed and every session ends."""
    await enforce("code_check:ip", client_ip(request))
    await enforce("code_check:email", user.email)
    await service.confirm_account_deletion(db, user, payload.code)
    return None


@router.post("/me/change-password", response_model=MessageResponse)
async def change_my_password(
    payload: ChangePasswordRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Changes the password and logs out every device, this one included."""
    await service.change_password(db, user, payload.current_password, payload.new_password)
    return MessageResponse(message="Your password has been changed. Please log in again.")


@router.post("/me/change-email", response_model=MessageResponse)
async def request_email_change(
    payload: ChangeEmailRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Step 1: check the password, then email a 6-digit code to the NEW address."""
    await enforce("email_code:ip", client_ip(request))
    await enforce("email_code:email", user.email)
    await service.request_email_change(db, user, payload.new_email, payload.password)
    return MessageResponse(message=f"We sent a 6-digit code to {payload.new_email}.")


@router.post("/me/change-email/confirm", response_model=UserProfile)
async def confirm_email_change(
    payload: ConfirmEmailChangeRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Step 2: the code from the new inbox. Returns the updated profile.
    Every session is ended (the email is part of the login): log in again."""
    await enforce("code_check:ip", client_ip(request))
    await enforce("code_check:email", user.email)
    return await service.confirm_email_change(db, user, payload.code)
