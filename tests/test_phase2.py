"""Phase 2 verification tests (Feature B: Document Tools & Editable Presets)."""

from __future__ import annotations

import io
import os
import sys
from pathlib import Path

import keyring
import pymupdf
import pytest
from fastapi.testclient import TestClient
from PIL import Image

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import config  # noqa: E402
import main as app_main  # noqa: E402
import security  # noqa: E402


@pytest.fixture()
def phase2_client(tmp_path, monkeypatch):
    store: dict[tuple[str, str], str] = {}

    monkeypatch.setattr(keyring, "get_password", lambda s, u: store.get((s, u)))
    monkeypatch.setattr(keyring, "set_password", lambda s, u, p: store.__setitem__((s, u), p))
    monkeypatch.setattr(keyring, "delete_password", lambda s, u: store.pop((s, u), None))
    monkeypatch.setattr(config, "USER_PRESETS_PATH", tmp_path / "presets_user.json")

    token = security.get_or_create_auth_token()
    client = TestClient(app_main.app)
    headers = {"X-Assistant-Token": token}
    return client, headers, tmp_path / "presets_user.json"


def _make_exif_rotated_jpeg(width: int = 200, height: int = 100) -> bytes:
    """Create a JPEG whose visual orientation is portrait (100x200) via EXIF tag 6 (90 CW)."""
    img = Image.new("RGB", (width, height), (20, 120, 220))
    # Put a red block on the left edge (after 90 CW rotation it moves to the TOP edge).
    for x in range(width // 2):
        for y in range(height):
            img.putpixel((x, y), (220, 30, 30))
    exif = img.getexif()
    exif[274] = 6  # Orientation: Rotate 90 CW
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=92, exif=exif.tobytes())
    return buf.getvalue()


def _make_transparent_png(width: int = 180, height: int = 80) -> bytes:
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    for x in range(30, 150):
        for y in range(25, 55):
            img.putpixel((x, y), (10, 10, 10, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_webp_image(width: int = 160, height: int = 120) -> bytes:
    img = Image.new("RGB", (width, height), (50, 160, 90))
    buf = io.BytesIO()
    img.save(buf, format="WEBP", quality=90)
    return buf.getvalue()


def _make_noisy_signature_jpeg(width: int = 600, height: int = 260) -> bytes:
    """Create a realistic larger JPEG that can be shrunk cleanly into [10, 20] KB."""
    raw = os.urandom(width * height * 3)
    img = Image.frombytes("RGB", (width, height), raw)
    # Draw crisp dark band simulating signature stroke density.
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=95)
    return buf.getvalue()


def _make_scanned_pdf(pages: int = 2, width: int = 1400, height: int = 1800) -> bytes:
    """Build a multi-page PDF with large high-res embedded JPEG images."""
    doc = pymupdf.open()
    for i in range(pages):
        page = doc.new_page(width=595, height=842)
        noise = os.urandom(width * height * 3)
        img = Image.frombytes("RGB", (width, height), noise)
        img_buf = io.BytesIO()
        img.save(img_buf, format="JPEG", quality=95)
        page.insert_image(page.rect, stream=img_buf.getvalue())
    out = io.BytesIO()
    doc.save(out)
    doc.close()
    return out.getvalue()


def _make_small_text_pdf() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 72), "Simple text PDF for Browsing Assistant test.")
    out = io.BytesIO()
    doc.save(out, garbage=4, deflate=1, use_objstms=True)
    doc.close()
    return out.getvalue()


def _make_encrypted_pdf() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 72), "Locked document.")
    out = io.BytesIO()
    doc.save(out, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="secret123", owner_pw="owner123")
    doc.close()
    return out.getvalue()


def test_exif_transposed_crop(phase2_client):
    client, headers, _ = phase2_client
    raw = _make_exif_rotated_jpeg(200, 100)
    # After EXIF transpose, visual size is 100x200 with RED at top half (y: 0..100).
    res = client.post(
        "/api/docs/image/process",
        headers=headers,
        files={"file": ("rotated.jpg", raw, "image/jpeg")},
        data={
            "output_format": "JPEG",
            "crop_x": "0",
            "crop_y": "0",
            "crop_w": "100",
            "crop_h": "80",
        },
    )
    assert res.status_code == 200
    assert res.headers["content-type"] == "image/jpeg"
    assert "X-Final-KB" in res.headers

    out_img = Image.open(io.BytesIO(res.content))
    assert out_img.size == (100, 80)
    r, g, b = out_img.getpixel((50, 20))
    assert r > 150 and g < 80 and b < 80  # Top cropped area is red, proving EXIF transpose ran BEFORE crop.


def test_transparent_png_to_jpeg_flattens_to_white(phase2_client):
    client, headers, _ = phase2_client
    png_bytes = _make_transparent_png()
    res = client.post(
        "/api/docs/image/process",
        headers=headers,
        files={"file": ("sig.png", png_bytes, "image/png")},
        data={"output_format": "JPEG", "subsampling": "0", "dpi": "200"},
    )
    assert res.status_code == 200
    out_img = Image.open(io.BytesIO(res.content))
    assert out_img.mode == "RGB"
    # Corner pixel was transparent; must now be white (not black).
    r, g, b = out_img.getpixel((2, 2))
    assert r > 245 and g > 245 and b > 245


def test_signature_min_max_kb_target(phase2_client):
    client, headers, _ = phase2_client
    raw = _make_noisy_signature_jpeg()
    res = client.post(
        "/api/docs/image/process",
        headers=headers,
        files={"file": ("sig.jpg", raw, "image/jpeg")},
        data={
            "output_format": "JPEG",
            "width": "400",
            "height": "180",
            "min_kb": "10",
            "max_kb": "20",
            "subsampling": "0",
        },
    )
    assert res.status_code == 200
    size_bytes = len(res.content)
    assert size_bytes <= 20_000
    assert size_bytes >= 10_000


def test_png_quantization_reduces_size(phase2_client):
    client, headers, _ = phase2_client
    noise = os.urandom(200 * 120 * 3)
    img = Image.frombytes("RGB", (200, 120), noise)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    raw = buf.getvalue()

    res = client.post(
        "/api/docs/image/process",
        headers=headers,
        files={"file": ("noisy.png", raw, "image/png")},
        data={"output_format": "PNG", "max_kb": "30"},
    )
    assert res.status_code == 200
    assert res.headers["content-type"] == "image/png"
    assert len(res.content) <= 30_000


def test_images_to_pdf_handles_png_and_webp(phase2_client):
    client, headers, _ = phase2_client
    png_bytes = _make_transparent_png()
    webp_bytes = _make_webp_image()
    res = client.post(
        "/api/docs/images-to-pdf",
        headers=headers,
        files=[
            ("files", ("a.png", png_bytes, "image/png")),
            ("files", ("b.webp", webp_bytes, "image/webp")),
        ],
    )
    assert res.status_code == 200
    assert res.headers["content-type"] == "application/pdf"
    assert "WebP" in res.headers.get("X-Warnings", "")

    doc = pymupdf.open(stream=res.content, filetype="pdf")
    assert len(doc) == 2
    doc.close()


def test_scanned_pdf_compression_shrinks_and_preserves_pages(phase2_client):
    client, headers, _ = phase2_client
    raw = _make_scanned_pdf(pages=2)
    orig_size = len(raw)

    res = client.post(
        "/api/docs/pdf/compress",
        headers=headers,
        files={"file": ("scan.pdf", raw, "application/pdf")},
        data={"target_kb": "400"},
    )
    assert res.status_code == 200
    assert res.headers["content-type"] == "application/pdf"
    assert len(res.content) < orig_size

    out_doc = pymupdf.open(stream=res.content, filetype="pdf")
    assert len(out_doc) == 2
    out_doc.close()


def test_already_small_pdf_returns_original_with_warning(phase2_client):
    client, headers, _ = phase2_client
    raw = _make_small_text_pdf()

    res = client.post(
        "/api/docs/pdf/compress",
        headers=headers,
        files={"file": ("tiny.pdf", raw, "application/pdf")},
        data={"target_kb": "200"},
    )
    assert res.status_code == 200
    assert res.content == raw
    assert "already within target_kb" in res.headers.get("X-Warnings", "").lower()


def test_password_protected_pdf_returns_400(phase2_client):
    client, headers, _ = phase2_client
    raw = _make_encrypted_pdf()

    res = client.post(
        "/api/docs/pdf/compress",
        headers=headers,
        files={"file": ("locked.pdf", raw, "application/pdf")},
        data={"target_kb": "100"},
    )
    assert res.status_code == 400
    assert "password" in res.json()["detail"].lower()


def test_spoofed_file_rejected(phase2_client):
    client, headers, _ = phase2_client
    fake_jpg = b"NOT_A_REAL_IMAGE_AT_ALL_12345"
    res = client.post(
        "/api/docs/image/process",
        headers=headers,
        files={"file": ("photo.jpg", fake_jpg, "image/jpeg")},
        data={"output_format": "JPEG"},
    )
    assert res.status_code == 400


def test_preset_crud_and_reset(phase2_client):
    client, headers, user_presets_file = phase2_client

    # Bundled defaults loaded cleanly (SSC, UPSC, NEET UG, PAN).
    res = client.get("/api/presets", headers=headers)
    assert res.status_code == 200
    ids = {p["id"] for p in res.json()["presets"]}
    assert {"ssc_signature", "upsc_photo", "neet_photo", "pan_photo"}.issubset(ids)
    assert not user_presets_file.exists()

    # Create custom preset -> saved in user file, not bundled defaults.
    res = client.post(
        "/api/presets",
        headers=headers,
        json={"id": "college_id", "name": "College ID Photo", "portal": "College", "max_kb": 40},
    )
    assert res.status_code == 201
    assert user_presets_file.exists()

    # Update custom preset.
    res = client.put(
        "/api/presets/college_id",
        headers=headers,
        json={"max_kb": 35},
    )
    assert res.status_code == 200
    assert res.json()["preset"]["max_kb"] == 35.0

    # Delete custom preset.
    res = client.delete("/api/presets/college_id", headers=headers)
    assert res.status_code == 200
    assert res.json()["deleted"] is True

    # Edit default template, then reset back to defaults.
    res = client.put("/api/presets/ssc_signature", headers=headers, json={"max_kb": 25})
    assert res.status_code == 200
    assert res.json()["preset"]["max_kb"] == 25.0

    res = client.post("/api/presets/reset", headers=headers)
    assert res.status_code == 200
    ssc = next(p for p in res.json()["presets"] if p["id"] == "ssc_signature")
    assert ssc["max_kb"] == 20
    assert not user_presets_file.exists()
