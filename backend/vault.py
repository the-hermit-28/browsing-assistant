"""Encrypted local SQLite profile vault using Fernet + Windows keyring.

Privacy rule: never log decrypted profile values.
Backup warning: copying vault.db alone to another laptop CANNOT decrypt it
because the Fernet key lives in Windows Credential Manager (keyring).
"""

from __future__ import annotations

import logging
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

import config
import security

logger = logging.getLogger(config.APP_NAME)

_FIELD_KEY_RE = re.compile(r"^[a-z0-9_]{1,64}$")


def _get_cipher() -> Fernet:
    return Fernet(security.get_or_create_fernet_key())


def _connect(db_path: Path | None = None) -> sqlite3.Connection:
    target = db_path or config.VAULT_DB_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


def _normalize_field_key(field_key: str) -> str:
    cleaned = field_key.strip().lower()
    if not _FIELD_KEY_RE.match(cleaned):
        raise ValueError(
            "Invalid field key. Use lowercase letters, digits, and underscores only (1-64 chars)."
        )
    return cleaned


def init_db(db_path: Path | None = None) -> None:
    """Create the encrypted profile table if it does not exist yet."""
    with _connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS profile_fields (
                field_key TEXT PRIMARY KEY,
                value_encrypted TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.commit()
    logger.info("Vault database initialized at %s", db_path or config.VAULT_DB_PATH)


def get_all_fields(db_path: Path | None = None) -> dict[str, str]:
    """Return all profile fields decrypted in memory for user editing or matching."""
    cipher = _get_cipher()
    result: dict[str, str] = {}

    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT field_key, value_encrypted FROM profile_fields ORDER BY field_key"
        ).fetchall()

    for row in rows:
        try:
            decrypted = cipher.decrypt(row["value_encrypted"].encode("ascii")).decode(
                "utf-8"
            )
            result[row["field_key"]] = decrypted
        except InvalidToken:
            logger.warning(
                "Failed to decrypt field key '%s' (key mismatch or corrupted row).",
                row["field_key"],
            )
    return result


def upsert_fields(fields: dict[str, str], db_path: Path | None = None) -> int:
    """Encrypt and insert/update one or more profile fields.

    Returns the number of fields written.
    """
    if not fields:
        return 0

    cipher = _get_cipher()
    now_iso = datetime.now(timezone.utc).isoformat()
    prepared: list[tuple[str, str, str]] = []

    for raw_key, raw_value in fields.items():
        key = _normalize_field_key(raw_key)
        value_str = str(raw_value).strip()
        if not value_str:
            continue
        encrypted = cipher.encrypt(value_str.encode("utf-8")).decode("ascii")
        prepared.append((key, encrypted, now_iso))

    if not prepared:
        return 0

    with _connect(db_path) as conn:
        conn.executemany(
            """
            INSERT INTO profile_fields (field_key, value_encrypted, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(field_key) DO UPDATE SET
                value_encrypted = excluded.value_encrypted,
                updated_at = excluded.updated_at
            """,
            prepared,
        )
        conn.commit()

    # Log count and field keys only — never log values.
    logger.info("Vault upserted %d field(s): %s", len(prepared), [k for k, _, _ in prepared])
    return len(prepared)


def delete_field(field_key: str, db_path: Path | None = None) -> bool:
    """Delete a single profile field by key. Returns True if a row was removed."""
    key = _normalize_field_key(field_key)
    with _connect(db_path) as conn:
        cursor = conn.execute(
            "DELETE FROM profile_fields WHERE field_key = ?", (key,)
        )
        conn.commit()
        deleted = cursor.rowcount > 0

    if deleted:
        logger.info("Vault deleted field key '%s'.", key)
    return deleted
