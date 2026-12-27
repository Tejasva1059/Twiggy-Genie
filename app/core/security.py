"""Cryptographic and hashing helpers."""
import asyncio
import hashlib
import hmac
import secrets


def digest(value: str) -> str:
    """Return SHA-256 hex digest of a string."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def hash_password(password: str, salt: str) -> str:
    """Hash password synchronously with scrypt (compatible with Phase 1 hashes)."""
    return hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt.encode("utf-8"),
        n=16384,
        r=8,
        p=1,
    ).hex()


def verify_password_sync(password: str, salt: str, expected_hash: str) -> bool:
    """Verify password against stored scrypt hash using constant-time comparison."""
    if not salt or not expected_hash:
        return False
    computed = hash_password(password, salt)
    return hmac.compare_digest(computed, expected_hash)


async def hash_password_async(password: str, salt: str) -> str:
    """Run scrypt password hashing off the asyncio event loop."""
    return await asyncio.to_thread(hash_password, password, salt)


async def verify_password_async(password: str, salt: str, expected_hash: str) -> bool:
    """Run scrypt password verification off the asyncio event loop."""
    return await asyncio.to_thread(verify_password_sync, password, salt, expected_hash)


def new_token(nbytes: int = 32) -> str:
    """Generate a cryptographically random URL-safe token."""
    return secrets.token_urlsafe(nbytes)
