"""Small, dependency-free text helpers shared by several features."""

import re
import unicodedata
from pathlib import PurePath

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def mask_email(email: str | None) -> str:
    """'kashif@example.com' -> 'k***@example.com', for logs."""
    if not email or "@" not in email:
        return "***"
    local, domain = email.split("@", 1)
    return f"{local[:1]}***@{domain}"


def like_contains(term: str) -> str:
    """A LIKE pattern matching `term` anywhere, with %, _ and \\ escaped (use escape='\\\\')."""
    escaped = term.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def clean_filename(name: str | None, max_length: int = 255, fallback: str = "document") -> str:
    """The user's file name, safe to store and show: no path, no control characters, fits the column."""
    name = PurePath((name or "").replace("\\", "/")).name
    name = _CONTROL.sub("", unicodedata.normalize("NFC", name)).strip() or fallback
    if len(name) <= max_length:
        return name
    suffix = PurePath(name).suffix[:20]
    return name[: max_length - len(suffix)] + suffix


def strip_nul(text: str) -> str:
    """Postgres text columns cannot hold NUL characters (SQLite can)."""
    return text.replace("\x00", "")
