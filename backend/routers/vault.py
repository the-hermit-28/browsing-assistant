"""Router for viewing, saving, and deleting encrypted vault profile fields."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

import security
import vault as vault_store

router = APIRouter(
    prefix="/api/vault",
    tags=["Vault"],
    dependencies=[Depends(security.require_auth)],
)


class ProfileUpdateRequest(BaseModel):
    fields: dict[str, str] = Field(
        default_factory=dict,
        description="Mapping of normalized profile field keys (e.g., full_name, dob) to values.",
    )


@router.get("/profile")
def get_profile() -> dict:
    """Return decrypted profile fields from the local encrypted SQLite vault."""
    return {"fields": vault_store.get_all_fields()}


@router.put("/profile")
def update_profile(payload: ProfileUpdateRequest) -> dict:
    """Encrypt and upsert one or more profile fields."""
    try:
        saved_count = vault_store.upsert_fields(payload.fields)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    return {"saved_count": saved_count}


@router.delete("/profile/{field_key}")
def remove_profile_field(field_key: str) -> dict:
    """Delete a single profile field by key."""
    try:
        deleted = vault_store.delete_field(field_key)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Profile field '{field_key}' not found.",
        )
    return {"deleted": True, "field_key": field_key}
