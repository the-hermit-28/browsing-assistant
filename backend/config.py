"""Central configuration and path management for Browsing Assistant backend."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

APP_NAME = "BrowsingAssistant"
APP_VERSION = "1.0.0"

HOST = os.getenv("ASSISTANT_HOST", "127.0.0.1")
PORT = int(os.getenv("ASSISTANT_PORT", "8000"))
RUN_MODE = "packaged" if getattr(sys, "frozen", False) else "dev"

# Keyring service namespace (Windows Credential Manager)
KEYRING_SERVICE = "BrowsingAssistant"
KEYRING_FERNET_KEY = "vault_fernet_key"
KEYRING_AUTH_TOKEN = "local_api_token"
KEYRING_GEMINI_KEY = "gemini_api_key"

# Read-only bundled data directory (safe inside Program Files / PyInstaller bundle)
if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    BASE_DIR = Path(sys._MEIPASS) / "backend"
else:
    BASE_DIR = Path(__file__).resolve().parent

DATA_DIR = BASE_DIR / "data"

# User-writable runtime directory (always outside Program Files / repo)
_local_app_data = os.getenv("LOCALAPPDATA")
if _local_app_data:
    USER_DATA_DIR = Path(_local_app_data) / APP_NAME
else:
    USER_DATA_DIR = Path.home() / f".{APP_NAME.lower()}"

VAULT_DB_PATH = USER_DATA_DIR / "vault.db"
USER_PRESETS_PATH = USER_DATA_DIR / "presets_user.json"
LOG_DIR = USER_DATA_DIR / "logs"
LOG_FILE_PATH = LOG_DIR / "assistant.log"

# Upload & document guardrails (used by Feature B in Phase 2)
MAX_UPLOAD_MB = 25
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024
MAX_IMAGE_PIXELS = 40_000_000
MAX_PDF_PAGES = 100
MAX_IMAGES_TO_PDF_BATCH = 30

# CORS origins: tightly scoped to Chrome extension origin(s).
# Pinned public "key" in extension/manifest.json produces this deterministic ID.
# IMPORTANT: strip "key" from manifest.json before any Chrome Web Store upload.
PINNED_EXTENSION_ID = "gigkglojfecaefbifahlifboeeijnkbi"
PINNED_EXTENSION_ORIGIN = f"chrome-extension://{PINNED_EXTENSION_ID}"

_env_origins = os.getenv("ASSISTANT_CORS_ORIGINS", "")
CORS_ALLOW_ORIGINS: list[str] = [PINNED_EXTENSION_ORIGIN] + [
    origin.strip() for origin in _env_origins.split(",") if origin.strip()
]
CORS_ALLOW_ORIGIN_REGEX = None
CORS_EXPOSE_HEADERS = ["Content-Disposition", "X-Final-KB", "X-Warnings"]


def ensure_user_dirs() -> None:
    """Create user-writable directories under %LOCALAPPDATA%\\BrowsingAssistant\\."""
    USER_DATA_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)


def setup_logging() -> logging.Logger:
    """Configure file + console logging.

    Privacy rule: never pass decrypted profile values, auth tokens, or API keys
    to any logger call.
    """
    ensure_user_dirs()
    logger = logging.getLogger(APP_NAME)
    if logger.handlers:
        return logger

    logger.setLevel(logging.INFO)
    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
    )

    file_handler = logging.FileHandler(LOG_FILE_PATH, encoding="utf-8")
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)

    logger.propagate = False
    return logger
