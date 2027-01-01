"""Router exposing registered Scan menu actions."""

from __future__ import annotations

from fastapi import APIRouter, Depends

import action_registry
import security

router = APIRouter(
    prefix="/api/actions",
    tags=["Actions"],
    dependencies=[Depends(security.require_auth)],
)


@router.get("")
def list_actions() -> dict:
    """Return enabled Scan menu actions (v1: Autofill only)."""
    return {"actions": action_registry.get_enabled_actions()}
