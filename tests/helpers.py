"""Small helpers shared by test modules (fixtures live in conftest.py)."""

import re


def code_sent_to(outbox: list, email: str) -> str:
    """The 6-digit code in the latest email to this address."""
    for mail in reversed(outbox):
        if mail.to == email:
            found = re.search(r"\b(\d{6})\b", mail.body)
            if found:
                return found.group(1)
    raise AssertionError(f"no code was emailed to {email}")


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}
