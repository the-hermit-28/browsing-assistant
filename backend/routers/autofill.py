"""Router for Feature A: smart form field matching and field explanations."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

import field_explainer
import form_filler
import security

router = APIRouter(
    prefix="/api",
    dependencies=[Depends(security.require_auth)],
)


class OptionMeta(BaseModel):
    value: str
    label: Optional[str] = None


class FieldMeta(BaseModel):
    frame_id: int = 0
    field_id: str
    tag: str = "input"
    type: str = "text"
    name: Optional[str] = ""
    id: Optional[str] = ""
    placeholder: Optional[str] = ""
    label: Optional[str] = ""
    aria_label: Optional[str] = ""
    helper_text: Optional[str] = ""
    autocomplete: Optional[str] = ""
    options: list[OptionMeta] = Field(default_factory=list)


class MatchRequest(BaseModel):
    fields: list[FieldMeta] = Field(default_factory=list)


class ExplainRequest(BaseModel):
    label: str
    helper_text: Optional[str] = ""
    use_ai_fallback: bool = False


@router.post("/autofill/match", tags=["Autofill"])
def match_form_fields(payload: MatchRequest) -> dict[str, Any]:
    """Match scanned metadata against encrypted vault values (offline, zero APIs)."""
    results = form_filler.match_fields([f.model_dump() for f in payload.fields])
    matched_count = sum(1 for r in results if r["status"] == "matched")
    docs_count = sum(1 for r in results if r["status"] == "docs_bridge")
    skipped_count = sum(1 for r in results if r["status"] == "skipped")
    return {
        "results": results,
        "summary": {
            "total": len(results),
            "matched": matched_count,
            "docs_bridge": docs_count,
            "skipped": skipped_count,
        },
    }


@router.post("/explainer/explain", tags=["Explainer"])
def explain_form_field(payload: ExplainRequest) -> dict[str, Any]:
    """Explain a tricky form field via local glossary first, optional Gemini fallback second."""
    return field_explainer.explain_field(
        label=payload.label,
        helper_text=payload.helper_text or "",
        use_ai_fallback=payload.use_ai_fallback,
    )
