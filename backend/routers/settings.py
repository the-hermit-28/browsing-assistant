"""Router for non-secret settings and optional Gemini API key management."""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel

import config
import security

logger = logging.getLogger(config.APP_NAME)

router = APIRouter(
    prefix="/api/settings",
    tags=["Settings"],
    dependencies=[Depends(security.require_auth)],
)


class GeminiKeyRequest(BaseModel):
    api_key: Optional[str] = None


@router.get("")
def get_settings() -> dict:
    """Return non-secret app settings and configuration status."""
    return {
        "gemini_configured": security.get_gemini_api_key() is not None,
        "use_ai_fallback_default": False,
        "auth_required": True,
        "run_mode": config.RUN_MODE,
        "user_data_dir": str(config.USER_DATA_DIR),
        "upload_limits": {
            "max_upload_mb": config.MAX_UPLOAD_MB,
            "max_pdf_pages": config.MAX_PDF_PAGES,
            "max_images_to_pdf_batch": config.MAX_IMAGES_TO_PDF_BATCH,
        },
    }


@router.put("/gemini-key")
def update_gemini_key(payload: GeminiKeyRequest) -> dict:
    """Save or clear the optional Gemini API key in Windows Credential Manager.

    Never echoes or logs the key value.
    """
    configured = security.set_gemini_api_key(payload.api_key)
    logger.info(
        "Optional Gemini API key %s.",
        "updated" if configured else "cleared",
    )
    return {"gemini_configured": configured}
