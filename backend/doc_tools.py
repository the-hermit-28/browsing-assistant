"""100% local document processing tools (Pillow 13, img2pdf, PyMuPDF 2.3).

Zero external API calls — Aadhaar, PAN, marksheets, and signatures never leave this device.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from typing import Optional

import img2pdf
import pymupdf
from PIL import Image, ImageOps, UnidentifiedImageError

import config

# Protect against decompression bombs.
Image.MAX_IMAGE_PIXELS = config.MAX_IMAGE_PIXELS

# Explicit format allowlist so unexpected Pillow plugins are never triggered.
ALLOWED_IMAGE_FORMATS = ["JPEG", "PNG", "WEBP"]

_FORMAT_TO_MIME = {
    "JPEG": ("image/jpeg", ".jpg"),
    "PNG": ("image/png", ".png"),
    "WEBP": ("image/webp", ".webp"),
}

# Safe safety margin below decimal max_kb (max_kb * 1000 bytes) for strict portal checks.
_KB_SAFETY_FACTOR = 0.98
_MIN_SIDE_PX = 40


class DocProcessingError(Exception):
    """User-facing validation or processing error (mapped to HTTP 400/413)."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


@dataclass
class ProcessedFile:
    data: bytes
    media_type: str
    filename: str
    final_kb: float
    warnings: list[str] = field(default_factory=list)


def _bytes_to_kb(size_bytes: int) -> float:
    return round(size_bytes / 1000.0, 2)


def _enforce_upload_size(raw_bytes: bytes, label: str = "file") -> None:
    if not raw_bytes:
        raise DocProcessingError(f"Uploaded {label} is empty.")
    if len(raw_bytes) > config.MAX_UPLOAD_BYTES:
        raise DocProcessingError(
            f"Uploaded {label} exceeds maximum allowed size ({config.MAX_UPLOAD_MB} MB).",
            status_code=413,
        )


def _open_verified_image(raw_bytes: bytes, label: str = "image") -> Image.Image:
    _enforce_upload_size(raw_bytes, label=label)
    try:
        img = Image.open(io.BytesIO(raw_bytes), formats=ALLOWED_IMAGE_FORMATS)
        img.load()
        return img
    except Image.DecompressionBombError as exc:
        raise DocProcessingError(
            f"Uploaded {label} exceeds safe pixel limits ({config.MAX_IMAGE_PIXELS:,} pixels)."
        ) from exc
    except (UnidentifiedImageError, OSError, SyntaxError) as exc:
        raise DocProcessingError(
            f"Unsupported or corrupted {label}. Only valid JPEG, PNG, and WebP files are allowed."
        ) from exc


def _has_alpha(img: Image.Image) -> bool:
    return img.mode in ("RGBA", "LA", "PA") or (
        img.mode == "P" and "transparency" in img.info
    )


def _flatten_to_rgb(img: Image.Image) -> Image.Image:
    """Flatten RGBA / LA / transparent P images onto a clean white RGB canvas."""
    if _has_alpha(img):
        rgba = img.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.split()[3])
        return background
    if img.mode != "RGB":
        return img.convert("RGB")
    return img


def _encode_image(
    img: Image.Image,
    output_format: str,
    quality: Optional[int] = None,
    subsampling: Optional[int] = None,
    dpi: Optional[int] = None,
    quantize_colors: Optional[int] = None,
) -> bytes:
    buf = io.BytesIO()
    save_kwargs: dict = {}

    if dpi is not None and dpi > 0:
        save_kwargs["dpi"] = (dpi, dpi)

    if output_format == "JPEG":
        rgb = _flatten_to_rgb(img)
        save_kwargs["quality"] = 85 if quality is None else quality
        save_kwargs["optimize"] = True
        if subsampling in (0, 1, 2):
            save_kwargs["subsampling"] = subsampling
        rgb.save(buf, format="JPEG", **save_kwargs)
    elif output_format == "WEBP":
        save_kwargs["quality"] = 85 if quality is None else quality
        save_kwargs["method"] = 4
        img.save(buf, format="WEBP", **save_kwargs)
    elif output_format == "PNG":
        target = img
        if quantize_colors is not None:
            # PNG compression uses palette quantization + optimize, not JPEG quality.
            base = _flatten_to_rgb(img) if _has_alpha(img) else img.convert("RGB")
            target = base.quantize(colors=quantize_colors, method=Image.Quantize.MEDIANCUT)
        save_kwargs["optimize"] = True
        target.save(buf, format="PNG", **save_kwargs)
    else:
        raise DocProcessingError(f"Unsupported output format: {output_format}")

    return buf.getvalue()


def _resize_to_target(
    img: Image.Image,
    width: Optional[int],
    height: Optional[int],
    keep_aspect: bool,
) -> Image.Image:
    if not width and not height:
        return img

    orig_w, orig_h = img.size
    if width and height:
        if keep_aspect:
            copy = img.copy()
            copy.thumbnail((width, height), Image.Resampling.LANCZOS)
            return copy
        return img.resize((width, height), Image.Resampling.LANCZOS)
    if width:
        new_h = max(1, round(orig_h * (width / orig_w)))
        return img.resize((width, new_h), Image.Resampling.LANCZOS)
    new_w = max(1, round(orig_w * (height / orig_h)))
    return img.resize((new_w, height), Image.Resampling.LANCZOS)


def _binary_search_lossy_bytes(
    img: Image.Image,
    output_format: str,
    target_bytes: int,
    min_quality: int,
    max_quality: int,
    subsampling: Optional[int],
    dpi: Optional[int],
) -> tuple[bytes, int]:
    """Binary search JPEG/WebP quality to land as sharply as possible <= target_bytes."""
    low, high = min_quality, max_quality
    best_data: Optional[bytes] = None
    best_q = min_quality

    while low <= high:
        mid = (low + high) // 2
        candidate = _encode_image(
            img,
            output_format=output_format,
            quality=mid,
            subsampling=subsampling,
            dpi=dpi,
        )
        if len(candidate) <= target_bytes:
            best_data = candidate
            best_q = mid
            low = mid + 1
        else:
            high = mid - 1

    if best_data is not None:
        return best_data, best_q

    fallback = _encode_image(
        img,
        output_format=output_format,
        quality=min_quality,
        subsampling=subsampling,
        dpi=dpi,
    )
    return fallback, min_quality


def _fit_png_to_max_bytes(
    img: Image.Image,
    target_bytes: int,
    dpi: Optional[int],
    warnings: list[str],
) -> bytes:
    """Reduce PNG size using palette quantization and gentle resizing (never JPEG quality)."""
    best = _encode_image(img, output_format="PNG", dpi=dpi)
    if len(best) <= target_bytes:
        return best

    for colors in (256, 128, 64, 32, 16):
        candidate = _encode_image(img, output_format="PNG", dpi=dpi, quantize_colors=colors)
        if len(candidate) <= target_bytes:
            warnings.append(f"PNG quantized to {colors} colors to meet max_kb limit.")
            return candidate
        if len(candidate) < len(best):
            best = candidate

    working = img.copy()
    for _ in range(10):
        new_w = max(_MIN_SIDE_PX, int(working.width * 0.9))
        new_h = max(_MIN_SIDE_PX, int(working.height * 0.9))
        if (new_w, new_h) == working.size:
            break
        working = working.resize((new_w, new_h), Image.Resampling.LANCZOS)
        candidate = _encode_image(working, output_format="PNG", dpi=dpi, quantize_colors=64)
        if len(candidate) <= target_bytes:
            warnings.append("PNG resized and quantized to meet max_kb limit.")
            return candidate
        if len(candidate) < len(best):
            best = candidate

    warnings.append("Could not reach target max_kb for PNG without severe degradation.")
    return best


def _pad_jpeg_if_below_min_kb(
    img: Image.Image,
    output_format: str,
    current_data: bytes,
    min_bytes: int,
    max_bytes: Optional[int],
    subsampling: Optional[int],
    dpi: Optional[int],
) -> bytes:
    """Try higher quality / larger encoding first if result is below min_kb."""
    if len(current_data) >= min_bytes:
        return current_data

    if output_format in ("JPEG", "WEBP"):
        for q in (90, 95, 98, 100):
            candidate = _encode_image(
                img,
                output_format=output_format,
                quality=q,
                subsampling=0 if output_format == "JPEG" else subsampling,
                dpi=dpi,
            )
            if max_bytes is not None and len(candidate) > max_bytes:
                break
            if len(candidate) >= len(current_data):
                current_data = candidate
            if len(current_data) >= min_bytes:
                return current_data

    return current_data


def process_image(
    raw_bytes: bytes,
    output_format: str = "JPEG",
    crop_x: Optional[int] = None,
    crop_y: Optional[int] = None,
    crop_w: Optional[int] = None,
    crop_h: Optional[int] = None,
    width: Optional[int] = None,
    height: Optional[int] = None,
    keep_aspect: bool = True,
    min_kb: Optional[float] = None,
    max_kb: Optional[float] = None,
    dpi: Optional[int] = None,
    subsampling: Optional[int] = None,
) -> ProcessedFile:
    """Crop, resize, flatten, convert, and optionally fit image within [min_kb, max_kb]."""
    fmt = output_format.strip().upper()
    if fmt == "JPG":
        fmt = "JPEG"
    if fmt not in _FORMAT_TO_MIME:
        raise DocProcessingError("Output format must be JPEG, PNG, or WEBP.")

    if min_kb is not None and min_kb < 0:
        raise DocProcessingError("min_kb must be >= 0.")
    if max_kb is not None and max_kb <= 0:
        raise DocProcessingError("max_kb must be > 0.")
    if min_kb is not None and max_kb is not None and min_kb > max_kb:
        raise DocProcessingError("min_kb cannot be greater than max_kb.")

    warnings: list[str] = []
    img = _open_verified_image(raw_bytes, label="image")

    # CRITICAL: Apply EXIF orientation BEFORE crop coordinates.
    img = ImageOps.exif_transpose(img)

    # Optional crop
    if all(v is not None for v in (crop_x, crop_y, crop_w, crop_h)):
        if crop_w <= 0 or crop_h <= 0:
            raise DocProcessingError("Crop width and height must be positive.")
        left = max(0, min(crop_x, img.width - 1))
        top = max(0, min(crop_y, img.height - 1))
        right = max(left + 1, min(left + crop_w, img.width))
        bottom = max(top + 1, min(top + crop_h, img.height))
        img = img.crop((left, top, right, bottom))

    # Flatten transparency onto white RGB before JPEG output.
    if fmt == "JPEG":
        img = _flatten_to_rgb(img)

    # Optional resize
    if width is not None and width <= 0:
        raise DocProcessingError("width must be > 0.")
    if height is not None and height <= 0:
        raise DocProcessingError("height must be > 0.")
    img = _resize_to_target(img, width=width, height=height, keep_aspect=keep_aspect)

    effective_subsampling = subsampling if fmt == "JPEG" else None
    max_bytes = int(max_kb * 1000 * _KB_SAFETY_FACTOR) if max_kb is not None else None
    hard_max_bytes = int(max_kb * 1000) if max_kb is not None else None
    min_bytes = int(min_kb * 1000) if min_kb is not None else None

    if max_bytes is None:
        output_bytes = _encode_image(
            img,
            output_format=fmt,
            quality=90 if fmt in ("JPEG", "WEBP") else None,
            subsampling=effective_subsampling,
            dpi=dpi,
        )
    elif fmt == "PNG":
        output_bytes = _fit_png_to_max_bytes(img, target_bytes=max_bytes, dpi=dpi, warnings=warnings)
    else:
        output_bytes, _q = _binary_search_lossy_bytes(
            img,
            output_format=fmt,
            target_bytes=max_bytes,
            min_quality=20,
            max_quality=95,
            subsampling=effective_subsampling,
            dpi=dpi,
        )
        # Gently downscale only if minimum quality still exceeds max_bytes.
        working = img
        while len(output_bytes) > max_bytes:
            new_w = max(_MIN_SIDE_PX, int(working.width * 0.9))
            new_h = max(_MIN_SIDE_PX, int(working.height * 0.9))
            if (new_w, new_h) == working.size:
                break
            working = working.resize((new_w, new_h), Image.Resampling.LANCZOS)
            output_bytes, _q = _binary_search_lossy_bytes(
                working,
                output_format=fmt,
                target_bytes=max_bytes,
                min_quality=20,
                max_quality=90,
                subsampling=effective_subsampling,
                dpi=dpi,
            )
            if len(output_bytes) <= max_bytes:
                warnings.append(
                    f"Image downscaled to {working.width}x{working.height}px to meet max_kb limit."
                )

    if min_bytes is not None and len(output_bytes) < min_bytes:
        output_bytes = _pad_jpeg_if_below_min_kb(
            img,
            output_format=fmt,
            current_data=output_bytes,
            min_bytes=min_bytes,
            max_bytes=hard_max_bytes,
            subsampling=effective_subsampling,
            dpi=dpi,
        )
        if len(output_bytes) < min_bytes:
            warnings.append(
                f"Output ({_bytes_to_kb(len(output_bytes))} KB) is below requested min_kb ({min_kb} KB)."
            )

    if hard_max_bytes is not None and len(output_bytes) > hard_max_bytes:
        warnings.append(
            f"Output ({_bytes_to_kb(len(output_bytes))} KB) is still above max_kb ({max_kb} KB)."
        )

    media_type, ext = _FORMAT_TO_MIME[fmt]
    return ProcessedFile(
        data=output_bytes,
        media_type=media_type,
        filename=f"processed{ext}",
        final_kb=_bytes_to_kb(len(output_bytes)),
        warnings=warnings,
    )


def images_to_pdf(images_bytes: list[bytes]) -> ProcessedFile:
    """Losslessly embed one or more images into a PDF via img2pdf."""
    if not images_bytes:
        raise DocProcessingError("Provide at least one image.")
    if len(images_bytes) > config.MAX_IMAGES_TO_PDF_BATCH:
        raise DocProcessingError(
            f"Too many images in batch (max {config.MAX_IMAGES_TO_PDF_BATCH})."
        )

    prepared_streams: list[bytes] = []
    warnings: list[str] = []

    for idx, raw in enumerate(images_bytes, start=1):
        img = _open_verified_image(raw, label=f"image #{idx}")
        fmt = (img.format or "").upper()
        needs_convert = fmt == "WEBP" or _has_alpha(img)

        if needs_convert:
            # Apply EXIF transpose first if converting, and flatten alpha onto white RGB.
            converted = _flatten_to_rgb(ImageOps.exif_transpose(img))
            buf = io.BytesIO()
            converted.save(buf, format="JPEG", quality=92, optimize=True)
            prepared_streams.append(buf.getvalue())
            if fmt == "WEBP":
                warnings.append(f"Image #{idx} (WebP) converted to JPEG before PDF embedding.")
            elif _has_alpha(img):
                warnings.append(f"Image #{idx} transparency flattened onto white background.")
        else:
            # Keep original JPEG/PNG bytes untouched for lossless embedding + EXIF rotation.
            prepared_streams.append(raw)

    try:
        pdf_bytes = img2pdf.convert(
            prepared_streams,
            rotation=img2pdf.Rotation.ifvalid,
        )
    except Exception as exc:
        raise DocProcessingError(f"Failed to build PDF from images: {exc}") from exc

    return ProcessedFile(
        data=pdf_bytes,
        media_type="application/pdf",
        filename="combined.pdf",
        final_kb=_bytes_to_kb(len(pdf_bytes)),
        warnings=warnings,
    )


def _pdf_has_signatures(doc: pymupdf.Document) -> bool:
    for page in doc:
        for widget in page.widgets() or []:
            if widget.field_type == pymupdf.PDF_WIDGET_TYPE_SIGNATURE:
                return True
    return False


def compress_pdf(
    raw_bytes: bytes,
    target_kb: Optional[float] = None,
    min_kb: Optional[float] = None,
    dpi_threshold: Optional[int] = None,
    dpi_target: Optional[int] = None,
    quality: Optional[int] = None,
) -> ProcessedFile:
    """Compress a PDF locally with PyMuPDF rewrite_images + save(garbage=4, deflate=1, use_objstms=True).

    Always re-opens the original PDF bytes on every compression attempt.
    Returns the original PDF untouched with a warning if compression enlarges it.
    """
    _enforce_upload_size(raw_bytes, label="PDF")
    if min_kb is not None and min_kb < 0:
        raise DocProcessingError("min_kb must be >= 0.")
    if target_kb is not None and target_kb <= 0:
        raise DocProcessingError("target_kb must be > 0.")
    if min_kb is not None and target_kb is not None and min_kb > target_kb:
        raise DocProcessingError("min_kb cannot be greater than target_kb.")

    warnings: list[str] = []

    try:
        probe = pymupdf.open(stream=raw_bytes, filetype="pdf")
    except Exception as exc:
        raise DocProcessingError(
            "Invalid or corrupted PDF file."
        ) from exc

    try:
        if probe.needs_pass:
            raise DocProcessingError(
                "Password-protected PDFs cannot be compressed. Please unlock it first."
            )
        original_page_count = len(probe)
        if original_page_count == 0:
            raise DocProcessingError("Uploaded PDF has no pages.")
        if original_page_count > config.MAX_PDF_PAGES:
            raise DocProcessingError(
                f"PDF exceeds maximum allowed page count ({config.MAX_PDF_PAGES} pages)."
            )
        if _pdf_has_signatures(probe):
            warnings.append(
                "PDF contains digital signature field(s); re-saving may invalidate signatures."
            )
    finally:
        probe.close()

    original_size = len(raw_bytes)
    target_bytes = int(target_kb * 1000) if target_kb is not None else None
    min_bytes = int(min_kb * 1000) if min_kb is not None else None

    if target_bytes is not None and original_size <= target_bytes:
        warnings.append("PDF is already within target_kb; returned original unchanged.")
        return ProcessedFile(
            data=raw_bytes,
            media_type="application/pdf",
            filename="compressed.pdf",
            final_kb=_bytes_to_kb(original_size),
            warnings=warnings,
        )

    # Descending (dpi_threshold, dpi_target, quality) profiles.
    # PyMuPDF requires 0 < dpi_target < dpi_threshold; otherwise dpi_target is ignored.
    if dpi_target is not None or quality is not None:
        safe_target = max(50, min(int(dpi_target or 120), 300))
        safe_threshold = (
            max(safe_target + 1, int(dpi_threshold))
            if dpi_threshold is not None
            else safe_target + 30
        )
        safe_quality = max(25, min(int(quality or 65), 95))
        profiles = [(safe_threshold, safe_target, safe_quality)]
    else:
        profiles = [
            (200, 150, 75),
            (160, 120, 65),
            (130, 100, 55),
            (110, 85, 45),
            (95, 72, 35),
        ]

    best_bytes = raw_bytes
    chosen_under_target: Optional[bytes] = None

    for p_thresh, p_target, p_quality in profiles:
        # Always re-open the ORIGINAL PDF bytes on every attempt.
        doc = pymupdf.open(stream=raw_bytes, filetype="pdf")
        try:
            doc.rewrite_images(
                dpi_threshold=p_thresh,
                dpi_target=p_target,
                quality=p_quality,
            )
            out_buf = io.BytesIO()
            # Note: deflate=1 uses universally compatible Flate (zlib).
            # We intentionally omit compression_effort=100 (documented for Brotli deflate=2).
            doc.save(
                out_buf,
                garbage=4,
                deflate=1,
                use_objstms=True,
            )
            candidate = out_buf.getvalue()
        finally:
            doc.close()

        # Verify page count remained identical.
        check_doc = pymupdf.open(stream=candidate, filetype="pdf")
        try:
            if len(check_doc) != original_page_count:
                raise DocProcessingError("PDF compression failed page-count integrity check.")
        finally:
            check_doc.close()

        if len(candidate) < len(best_bytes):
            best_bytes = candidate

        if target_bytes is not None and len(candidate) <= target_bytes:
            if min_bytes is not None and len(candidate) < min_bytes:
                # Keep searching or record as fallback if no candidate stays >= min_bytes.
                if chosen_under_target is None:
                    chosen_under_target = candidate
                break
            chosen_under_target = candidate
            break

    final_bytes = chosen_under_target if chosen_under_target is not None else best_bytes

    # Never return a larger file than the original.
    if len(final_bytes) >= original_size:
        warnings.append("Compression did not reduce file size; returned original PDF unchanged.")
        final_bytes = raw_bytes

    if min_bytes is not None and len(final_bytes) < min_bytes:
        warnings.append(
            f"Compressed PDF ({_bytes_to_kb(len(final_bytes))} KB) is below requested min_kb ({min_kb} KB)."
        )
    if target_bytes is not None and len(final_bytes) > target_bytes:
        warnings.append(
            f"Could not compress below target_kb ({target_kb} KB) without excessive quality loss; final size is {_bytes_to_kb(len(final_bytes))} KB."
        )

    return ProcessedFile(
        data=final_bytes,
        media_type="application/pdf",
        filename="compressed.pdf",
        final_kb=_bytes_to_kb(len(final_bytes)),
        warnings=warnings,
    )
