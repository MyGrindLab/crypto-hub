"""Passwords (scrypt), login tokens, and encryption of stored API keys (Fernet)."""

import hashlib
import hmac
import os
import secrets

from cryptography.fernet import Fernet

from app import db

# OWASP's scrypt recommendation: N=2^17, r=8, p=1 (128 MiB per hash). Tests lower it.
SCRYPT_N = 2**17
LEGACY_N = 2**14  # hashes stored as scrypt$salt$hash, before N was recorded


def _scrypt(password: str, salt: bytes, n: int) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=n, r=8, p=1, maxmem=256 * 1024 * 1024)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"scrypt${SCRYPT_N}${salt.hex()}${_scrypt(password, salt, SCRYPT_N).hex()}"


def _parse(stored: str) -> tuple[int, bytes, str] | None:
    parts = stored.split("$")
    try:
        if len(parts) == 4 and parts[0] == "scrypt":
            return int(parts[1]), bytes.fromhex(parts[2]), parts[3]
        if len(parts) == 3 and parts[0] == "scrypt":
            return LEGACY_N, bytes.fromhex(parts[1]), parts[2]
    except ValueError:
        return None
    return None


def check_password(password: str, stored: str | None) -> bool:
    """Constant work whether or not the user exists: pass stored=None for an unknown username."""
    parsed = _parse(stored) if stored else None
    if parsed is None:
        _scrypt(password, b"\0" * 16, SCRYPT_N)  # same cost as a real check: no user enumeration
        return False
    n, salt, digest = parsed
    return hmac.compare_digest(_scrypt(password, salt, n).hex(), digest)


def needs_rehash(stored: str) -> bool:
    parsed = _parse(stored)
    return parsed is None or parsed[0] != SCRYPT_N


def new_token() -> tuple[str, str]:
    """(token for the client, sha256 to store): a leaked database holds no usable token."""
    token = secrets.token_urlsafe(32)
    return token, token_hash(token)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def token_ttl_ms() -> int:
    return int(float(os.getenv("TOKEN_TTL_DAYS", "30")) * 86_400_000)


_fernet: Fernet | None = None


def check_secret() -> None:
    """In production: stop startup unless APP_SECRET is set and is a valid Fernet key."""
    if os.getenv("APP_ENV", "development") != "production":
        return
    key = os.getenv("APP_SECRET")
    if not key:
        raise RuntimeError("APP_SECRET must be set in production (see infrastructure/.env.prod)")
    try:
        Fernet(key)
    except ValueError as exc:
        raise RuntimeError(
            "APP_SECRET is not a valid key: generate one with `make secret`"
        ) from exc


def fernet() -> Fernet:
    """APP_SECRET if set (required in production), else a key generated once into DATA_DIR."""
    global _fernet
    if _fernet is None:
        key = os.getenv("APP_SECRET")
        if not key:
            path = os.path.join(db.DATA_DIR, "secret.key")
            if not os.path.exists(path):
                os.makedirs(db.DATA_DIR, exist_ok=True)
                with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
                    f.write(Fernet.generate_key())
            with open(path, "rb") as f:
                key = f.read().strip()
        _fernet = Fernet(key)
    return _fernet


def encrypt(value: str | None) -> str | None:
    return fernet().encrypt(value.encode()).decode() if value else None


def decrypt(value: str | None) -> str | None:
    return fernet().decrypt(value.encode()).decode() if value else None
