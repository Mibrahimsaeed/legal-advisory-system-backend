"""
Sends emails: sign-up verification codes, password reset codes and
email-change codes.

Three ways to send, picked from .env in this order:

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

3. Neither set (the default in development): the email is printed to the
   backend terminal instead, so every flow can be tested without an email account.
"""

import asyncio
import smtplib
from email.message import EmailMessage
from email.utils import parseaddr

import requests

from config.logging import get_logger
from config.settings import get_settings

logger = get_logger("email")

BREVO_URL = "https://api.brevo.com/v3/smtp/email"


def _send_smtp(to: str, subject: str, body: str) -> None:
    settings = get_settings()
    msg = EmailMessage()
    msg["From"] = settings.email_from or settings.smtp_user
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)

    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20) as server:
        server.starttls()
        server.login(settings.smtp_user, settings.smtp_password)
        server.send_message(msg)


def _send_brevo(to: str, subject: str, body: str) -> None:
    settings = get_settings()
    name, address = parseaddr(settings.email_from or "")
    if not address:
        raise RuntimeError("EMAIL_FROM must be set to a sender address verified in Brevo")

    response = requests.post(
        BREVO_URL,
        headers={"api-key": settings.brevo_api_key, "accept": "application/json"},
        json={
            "sender": {"name": name or "Smart Legal Advisory", "email": address},
            "to": [{"email": to}],
            "subject": subject,
            "textContent": body,
        },
        timeout=20,
    )
    if response.status_code >= 400:
        raise RuntimeError(f"Brevo rejected the email ({response.status_code}): {response.text[:300]}")


async def send_email(to: str, subject: str, body: str) -> None:
    settings = get_settings()
    if settings.brevo_api_key:
        sender = _send_brevo
    elif settings.smtp_host and settings.smtp_user and settings.smtp_password:
        sender = _send_smtp
    else:
        # Development fallback: show the email in the terminal.
        print(
            "\n" + "=" * 60
            + f"\nEMAIL (not sent, no email service configured)\nTo: {to}\nSubject: {subject}\n\n{body}\n"
            + "=" * 60 + "\n",
            flush=True,
        )
        return
    # Both senders block, so run them off the event loop.
    await asyncio.to_thread(sender, to, subject, body)
    logger.info("email_sent", to=to, subject=subject)
