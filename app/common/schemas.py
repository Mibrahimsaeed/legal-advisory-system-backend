"""Field types shared by request schemas."""

from typing import Annotated

from pydantic import AfterValidator, EmailStr, Field


def _lower(value: str) -> str:
    return value.strip().lower()


def _bcrypt_fits(value: str) -> str:
    # bcrypt only looks at the first 72 bytes; refuse longer passwords rather
    # than silently ignoring the end of them.
    if len(value.encode()) > 72:
        raise ValueError("Password is too long (at most 72 bytes)")
    return value


# Every email the API accepts is stored and compared lowercased.
NormalizedEmail = Annotated[EmailStr, AfterValidator(_lower)]
NewPassword = Annotated[str, Field(min_length=8, max_length=72), AfterValidator(_bcrypt_fits)]
# Checked against a stored hash; long enough for any password ever accepted.
AnyPassword = Annotated[str, Field(min_length=1, max_length=128)]
PersonName = Annotated[str, Field(max_length=255)]
SixDigitCode = Annotated[str, Field(min_length=6, max_length=6, pattern=r"^\d{6}$")]
