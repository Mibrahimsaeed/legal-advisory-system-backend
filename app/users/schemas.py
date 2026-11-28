from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.common.schemas import AnyPassword, NewPassword, NormalizedEmail, PersonName, SixDigitCode


class UserProfile(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str
    full_name: str | None = None
    is_active: bool
    is_admin: bool = False
    is_email_verified: bool = False
    created_at: datetime


class UserUpdate(BaseModel):
    full_name: PersonName | None = None


class DeleteAccountRequest(BaseModel):
    """Delete account, step 1: the email and password again, not just a logged-in
    session, so a borrowed phone or a stray tap can't do it. A 6-digit code is
    then emailed to the account's address."""
    email: NormalizedEmail
    password: AnyPassword


class ConfirmDeleteAccountRequest(BaseModel):
    """Delete account, step 2: the 6-digit code from the email."""
    code: SixDigitCode


class ChangePasswordRequest(BaseModel):
    current_password: AnyPassword
    new_password: NewPassword


class ChangeEmailRequest(BaseModel):
    new_email: NormalizedEmail
    password: AnyPassword


class ConfirmEmailChangeRequest(BaseModel):
    code: SixDigitCode


class MessageResponse(BaseModel):
    message: str
