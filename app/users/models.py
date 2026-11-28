import uuid
from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Integer, String, false, func, text, true
from sqlalchemy.orm import Mapped, mapped_column

from db.base import Base


class User(Base):
    __tablename__ = "users"
    # Emails are stored lowercased (app/common/schemas.py normalises every
    # input), so the unique index also rejects Case@Example.com duplicates.
    __table_args__ = (CheckConstraint("email = lower(email)", name="email_lowercase"),)

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true(), nullable=False)
    # Admins can open the web dashboard. Set with: python3 scripts/make_admin.py <email>
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    # Set once the user enters the 6-digit code emailed at sign up (or proves the
    # address another way: password reset code, Google sign-in).
    is_email_verified: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    # Part of every token. Bumping it logs the user out everywhere (password
    # change or reset, email change, deactivation, "log out of all devices").
    token_version: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"), nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class EmailChangeCode(Base):
    """
    Pending email change: a 6-digit code sent to the NEW address. The email
    only changes once that code is entered, which proves the user owns it.
    Only a hash of the code is stored.
    """

    __tablename__ = "email_change_codes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    new_email: Mapped[str] = mapped_column(String(255), nullable=False)
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"), nullable=False)
    used: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AccountDeletionCode(Base):
    """
    Pending account deletion: after the user re-enters their email and
    password, a 6-digit code is emailed. The account is closed only once that
    code is entered, so a borrowed phone or a stolen session alone can't do it.
    Only a hash of the code is stored.
    """

    __tablename__ = "account_deletion_codes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"), nullable=False)
    used: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
