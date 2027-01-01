"""Keyring-backed secrets and X-Assistant-Token authentication dependency."""

from __future__ import annotations

import secrets
from typing import Optional

import keyring
from cryptography.fernet import Fernet
from fastapi import HTTPException, Security, status
from fastapi.security import APIKeyHeader

import config

# Exposes an "Authorize" button in FastAPI Swagger UI (/docs).
api_key_header = APIKeyHeader(
    name="X-Assistant-Token",
    auto_error=False,
    description="Local per-install auth token printed in the backend terminal on startup.",
)


def _get_or_create_secret(account: str, generator) -> str:
    """Fetch a secret from Windows Credential Manager, or create and store it."""
    existing = keyring.get_password(config.KEYRING_SERVICE, account)
    if existing:
        return existing
    created = generator()
    keyring.set_password(config.KEYRING_SERVICE, account, created)
    return created


def get_or_create_fernet_key() -> bytes:
    """Return the Fernet encryption key stored in Windows Credential Manager."""
    key_str = _get_or_create_secret(
        config.KEYRING_FERNET_KEY,
        lambda: Fernet.generate_key().decode("ascii"),
    )
    return key_str.encode("ascii")


def get_or_create_auth_token() -> str:
    """Return the local X-Assistant-Token stored in Windows Credential Manager."""
    return _get_or_create_secret(
        config.KEYRING_AUTH_TOKEN,
        lambda: secrets.token_urlsafe(32),
    )


def get_gemini_api_key() -> Optional[str]:
    """Return optional Gemini API key from keyring, or None if not configured."""
    value = keyring.get_password(config.KEYRING_SERVICE, config.KEYRING_GEMINI_KEY)
    return value if value else None


def set_gemini_api_key(api_key: Optional[str]) -> bool:
    """Save or clear the optional Gemini API key in Windows Credential Manager.

    Returns True if a key is now configured, False if cleared.
    """
    cleaned = (api_key or "").strip()
    if not cleaned:
        try:
            keyring.delete_password(config.KEYRING_SERVICE, config.KEYRING_GEMINI_KEY)
        except keyring.errors.PasswordDeleteError:
            pass
        return False

    keyring.set_password(config.KEYRING_SERVICE, config.KEYRING_GEMINI_KEY, cleaned)
    return True


def require_auth(
    provided_token: Optional[str] = Security(api_key_header),
) -> str:
    """FastAPI dependency enforcing X-Assistant-Token on protected endpoints."""
    expected_token = get_or_create_auth_token()
    if not provided_token or not secrets.compare_digest(provided_token, expected_token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid X-Assistant-Token header.",
        )
    return provided_token
