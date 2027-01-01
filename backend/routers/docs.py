"""Router for Feature B (local document tools) and editable Indian portal presets."""

from __future__ import annotations

import io
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

import doc_tools
import presets as preset_store
import security

router = APIRouter(
    prefix="/api",
    dependencies=[Depends(security.require_auth)],
)


class PresetPayload(BaseModel):
    id: Optional[str] = None
    name: Optional[str] = None
    portal: Optional[str] = None
    doc_type: Optional[str] = None
    format: Optional[str] = "JPEG"
    width: Optional[int] = None
    height: Optional[int] = None
    min_kb: Optional[float] = None
    max_kb: Optional[float] = None
    dpi: Optional[int] = None
    subsampling: Optional[int] = None
    template_note: Optional[str] = ""


def _sanitize_header_value(value: str) -> str:
    return value.replace("\r", " ").replace("\n", " ").strip()


def _stream_result(result: doc_tools.ProcessedFile) -> StreamingResponse:
    headers = {
        "Content-Disposition": f'attachment; filename="{result.filename}"',
        "X-Final-KB": f"{result.final_kb:.2f}",
        "X-Warnings": _sanitize_header_value(" | ".join(result.warnings)),
    }
    return StreamingResponse(
        io.BytesIO(result.data),
        media_type=result.media_type,
        headers=headers,
    )


# --- Editable Indian Portal Presets ---
@router.get("/presets", tags=["Presets"])
def get_presets() -> dict[str, Any]:
    return {"presets": preset_store.list_presets()}


@router.post("/presets", tags=["Presets"], status_code=status.HTTP_201_CREATED)
def add_preset(payload: PresetPayload) -> dict[str, Any]:
    try:
        created = preset_store.create_preset(payload.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"preset": created}


@router.put("/presets/{preset_id}", tags=["Presets"])
def edit_preset(preset_id: str, payload: PresetPayload) -> dict[str, Any]:
    try:
        updated = preset_store.update_preset(
            preset_id, payload.model_dump(exclude_unset=True)
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"preset": updated}


@router.delete("/presets/{preset_id}", tags=["Presets"])
def remove_preset(preset_id: str) -> dict[str, Any]:
    try:
        deleted = preset_store.delete_preset(preset_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Preset '{preset_id}' not found.")
    return {"deleted": True, "preset_id": preset_id}


@router.post("/presets/reset", tags=["Presets"])
def reset_all_presets() -> dict[str, Any]:
    return {"presets": preset_store.reset_presets()}


# --- Document Processing Endpoints (multipart/form-data ONLY) ---
@router.post("/docs/image/process", tags=["Documents"])
async def process_image_endpoint(
    file: UploadFile = File(...),
    output_format: str = Form("JPEG"),
    crop_x: Optional[int] = Form(None),
    crop_y: Optional[int] = Form(None),
    crop_w: Optional[int] = Form(None),
    crop_h: Optional[int] = Form(None),
    width: Optional[int] = Form(None),
    height: Optional[int] = Form(None),
    keep_aspect: bool = Form(True),
    min_kb: Optional[float] = Form(None),
    max_kb: Optional[float] = Form(None),
    dpi: Optional[int] = Form(None),
    subsampling: Optional[int] = Form(None),
) -> StreamingResponse:
    raw = await file.read()
    try:
        result = doc_tools.process_image(
            raw_bytes=raw,
            output_format=output_format,
            crop_x=crop_x,
            crop_y=crop_y,
            crop_w=crop_w,
            crop_h=crop_h,
            width=width,
            height=height,
            keep_aspect=keep_aspect,
            min_kb=min_kb,
            max_kb=max_kb,
            dpi=dpi,
            subsampling=subsampling,
        )
    except doc_tools.DocProcessingError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return _stream_result(result)


@router.post("/docs/images-to-pdf", tags=["Documents"])
async def images_to_pdf_endpoint(
    files: list[UploadFile] = File(...),
) -> StreamingResponse:
    raw_list = [await f.read() for f in files]
    try:
        result = doc_tools.images_to_pdf(raw_list)
    except doc_tools.DocProcessingError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return _stream_result(result)


@router.post("/docs/pdf/compress", tags=["Documents"])
async def compress_pdf_endpoint(
    file: UploadFile = File(...),
    target_kb: Optional[float] = Form(None),
    min_kb: Optional[float] = Form(None),
    dpi_threshold: Optional[int] = Form(None),
    dpi_target: Optional[int] = Form(None),
    quality: Optional[int] = Form(None),
) -> StreamingResponse:
    raw = await file.read()
    try:
        result = doc_tools.compress_pdf(
            raw_bytes=raw,
            target_kb=target_kb,
            min_kb=min_kb,
            dpi_threshold=dpi_threshold,
            dpi_target=dpi_target,
            quality=quality,
        )
    except doc_tools.DocProcessingError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return _stream_result(result)
