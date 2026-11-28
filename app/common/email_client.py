"""
Sending email: sign-up verification codes, password reset codes, email-change
codes and account notices.

One Mailer is chosen from .env the first time it is needed:

1. Brevo (recommended for deployment). Sends over HTTPS, so it works on hosts
   that block SMTP, such as Render's free plan. Free account at brevo.com:

    BREVO_API_KEY=xkeysib-...
    EMAIL_FROM=Smart Legal Advisory <yourproject@gmail.com>   # a sender verified in Brevo

2. SMTP, e.g. a Gmail account with an App Password:

    SMTP_HOST=smtp.gmail.com
    SMTP_PORT=587
    SMTP_USER=yourproject@gmail.com
    SMTP_PASSWORD=your-16-char-app-password
    EMAIL_FROM=Smart Legal Advisory <yourproject@gmail.com>

3. Neither set: nothing is sent. In development (APP_ENV=development) the
   email, code included, is printed in the backend terminal so every flow can
   be tried without an email account. Anywhere else only a warning is logged:
   codes must never end up in production logs.

Callers use send_code() / send_notice(). Both log failures and never raise, so
a mail outage can't turn an already-saved change into a 500.
Tests swap the mailer with set_mailer(InMemoryMailer()).
"""

import asyncio
import smtplib
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import parseaddr
from typing import Literal, Protocol

import requests

from app.common.text import mask_email
from config.logging import get_logger
from config.settings import get_settings

logger = get_logger("email")

BREVO_URL = "https://api.brevo.com/v3/smtp/email"
SIGNATURE = "Smart Legal Advisory System"

# Every kind of emailed 6-digit code (app/auth/codes.py keeps one table per kind).
CodePurpose = Literal["verify_email", "reset_password", "change_email", "delete_account"]


class Mailer(Protocol):
    name: str

    async def send(self, to: str, subject: str, body: str) -> None: ...

    def status(self) -> dict:
        """{"status": "ok" | "not_configured", "detail": str} for the admin system page."""
        ...


class BrevoMailer:
    name = "brevo"

    def __init__(self, api_key: str, sender: str | None):
        self._api_key = api_key
        self._sender_name, self._sender_address = parseaddr(sender or "")

    def _post(self, to: str, subject: str, body: str) -> None:
        if not self._sender_address:
            raise RuntimeError("EMAIL_FROM must be set to a sender address verified in Brevo")
        response = requests.post(
            BREVO_URL,
            headers={"api-key": self._api_key, "accept": "application/json"},
            json={
                "sender": {"name": self._sender_name or "Smart Legal Advisory", "email": self._sender_address},
                "to": [{"email": to}],
                "subject": subject,
                "textContent": body,
            },
            timeout=20,
        )
        if response.status_code >= 400:
            raise RuntimeError(f"Brevo rejected the email ({response.status_code}): {response.text[:300]}")

    async def send(self, to: str, subject: str, body: str) -> None:
        await asyncio.to_thread(self._post, to, subject, body)

    def status(self) -> dict:
        if not self._sender_address:
            return {"status": "error", "detail": "Brevo key set but EMAIL_FROM is missing"}
        return {"status": "ok", "detail": "Sending through Brevo"}


class SmtpMailer:
    name = "smtp"

    def __init__(self, host: str, port: int, user: str, password: str, sender: str | None):
        self._host, self._port, self._user, self._password = host, port, user, password
        self._sender = sender or user

    def _send(self, to: str, subject: str, body: str) -> None:
        msg = EmailMessage()
        msg["From"] = self._sender
        msg["To"] = to
        msg["Subject"] = subject
        msg.set_content(body)
        with smtplib.SMTP(self._host, self._port, timeout=20) as server:
            server.starttls()
            server.login(self._user, self._password)
            server.send_message(msg)

    async def send(self, to: str, subject: str, body: str) -> None:
        await asyncio.to_thread(self._send, to, subject, body)

    def status(self) -> dict:
        return {"status": "ok", "detail": f"Sending through SMTP ({self._host})"}


class ConsoleMailer:
    """No email service configured. Prints the email only in development."""

    name = "console"

    def __init__(self, show_body: bool):
        self._show_body = show_body

    async def send(self, to: str, subject: str, body: str) -> None:
        if self._show_body:
            print(
                "\n" + "=" * 60
                + f"\nEMAIL (not sent, no email service configured)\nTo: {to}\nSubject: {subject}\n\n{body}\n"
                + "=" * 60 + "\n",
                flush=True,
            )
        else:
            logger.warning("email_not_sent_no_mailer", to=mask_email(to), subject=subject)

    def status(self) -> dict:
        detail = "Codes are printed in the server terminal" if self._show_body else "No email service set: emails are not sent"
        return {"status": "not_configured", "detail": detail}


@dataclass
class SentEmail:
    to: str
    subject: str
    body: str

    def __getitem__(self, key: str) -> str:  # mail["to"] in tests
        return getattr(self, key)


@dataclass
class InMemoryMailer:
    """Test double: keeps every email in `outbox`."""

    name: str = "memory"
    outbox: list[SentEmail] = field(default_factory=list)
    fail: bool = False

    async def send(self, to: str, subject: str, body: str) -> None:
        if self.fail:
            raise RuntimeError("simulated mail outage")
        self.outbox.append(SentEmail(to, subject, body))

    def status(self) -> dict:
        return {"status": "ok", "detail": "In-memory test mailer"}


def build_mailer() -> Mailer:
    s = get_settings()
    if s.brevo_api_key:
        return BrevoMailer(s.brevo_api_key, s.email_from)
    if s.smtp_host and s.smtp_user and s.smtp_password:
        return SmtpMailer(s.smtp_host, s.smtp_port, s.smtp_user, s.smtp_password, s.email_from)
    return ConsoleMailer(show_body=s.is_development)


_mailer: Mailer | None = None


def get_mailer() -> Mailer:
    global _mailer
    if _mailer is None:
        _mailer = build_mailer()
    return _mailer


def set_mailer(mailer: Mailer | None) -> None:
    """Swap the mailer (tests). None goes back to the one configured in .env."""
    global _mailer
    _mailer = mailer


# --------------------------------------------------------------------- messages

def _greeting(name: str | None) -> str:
    return f"Hello{(' ' + name) if name else ''},"


def _code_email(purpose: CodePurpose, code: str, minutes: int, name: str | None, new_email: str | None) -> tuple[str, str]:
    if purpose == "verify_email":
        return (
            "Verify your Smart Legal Advisory account",
            f"{_greeting(name)}\n\nYour verification code is: {code}\n\n"
            f"It expires in {minutes} minutes. If you didn't create an account, you can ignore this email.\n\n{SIGNATURE}",
        )
    if purpose == "reset_password":
        return (
            "Your Smart Legal Advisory password reset code",
            f"{_greeting(name)}\n\nYour password reset code is: {code}\n\n"
            f"It expires in {minutes} minutes. If you didn't ask to reset your password, you can ignore this email.\n\n"
            f"{SIGNATURE}",
        )
    if purpose == "delete_account":
        return (
            "Confirm deleting your Smart Legal Advisory account",
            f"{_greeting(name)}\n\nYour account deletion code is: {code}\n\n"
            f"Enter it in the app to permanently close your account. It expires in {minutes} minutes.\n\n"
            "If you didn't ask to delete your account, don't share this code with anyone and change your "
            f"password, because someone else knows it.\n\n{SIGNATURE}",
        )
    return (
        "Confirm your new email for Smart Legal Advisory",
        f"Your confirmation code is: {code}\n\nEnter it in the app to make {new_email} your account email. "
        f"It expires in {minutes} minutes.\n\nIf you didn't ask for this, you can ignore this email.\n\n{SIGNATURE}",
    )


async def _deliver(to: str, subject: str, body: str, kind: str) -> bool:
    try:
        await get_mailer().send(to, subject, body)
    except Exception as exc:
        logger.error("email_failed", kind=kind, to=mask_email(to), error=str(exc)[:300])
        return False
    logger.info("email_sent", kind=kind, to=mask_email(to))
    return True


async def send_code(
    to: str, purpose: CodePurpose, code: str, *, name: str | None = None, new_email: str | None = None
) -> bool:
    minutes = get_settings().password_reset_code_minutes
    subject, body = _code_email(purpose, code, minutes, name, new_email)
    return await _deliver(to, subject, body, purpose)


async def send_notice(to: str, subject: str, text: str) -> bool:
    return await _deliver(to, subject, f"{text}\n\n{SIGNATURE}", "notice")
