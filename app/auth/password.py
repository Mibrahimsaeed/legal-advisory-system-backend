"""bcrypt password hashing (cost 12). Hashes made earlier by passlib are the same format."""

import bcrypt

from config.settings import get_settings

_ROUNDS = get_settings().bcrypt_rounds
# A real hash of a random password: checking against it when an email is
# unknown makes "no such user" take as long as "wrong password".
_DUMMY_HASH = bcrypt.hashpw(b"timing-equaliser-not-a-real-password", bcrypt.gensalt(_ROUNDS))


def _bytes(plain_password: str) -> bytes:
    return plain_password.encode()[:72]  # bcrypt's limit; new passwords are validated to fit


def hash_password(plain_password: str) -> str:
    """Turn a plain password into an irreversible hash, safe to store in the DB."""
    return bcrypt.hashpw(_bytes(plain_password), bcrypt.gensalt(_ROUNDS)).decode()


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Check a login attempt's password against the stored hash."""
    try:
        return bcrypt.checkpw(_bytes(plain_password), hashed_password.encode())
    except ValueError:  # malformed hash
        return False


def burn_time(plain_password: str) -> None:
    """Spend as long as verify_password would, for unknown accounts."""
    bcrypt.checkpw(_bytes(plain_password), _DUMMY_HASH)


def unusable_password_hash() -> str:
    """A hash no password matches (accounts that sign in with Google only, until reset)."""
    import secrets

    return hash_password(secrets.token_urlsafe(48)[:60])
