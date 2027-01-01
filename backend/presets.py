"""Editable Indian portal preset manager.

Bundled defaults live read-only in backend/data/presets_default.json.
User edits and custom presets are stored under %LOCALAPPDATA%\\BrowsingAssistant\\presets_user.json.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import config

_PRESET_ID_RE = re.compile(r"^[a-z0-9_-]{1,64}$")


def _default_path() -> Path:
    return config.DATA_DIR / "presets_default.json"


def _user_path() -> Path:
    return config.USER_PRESETS_PATH


def _load_json_list(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    return data if isinstance(data, list) else []


def _save_user_state(overrides: dict[str, dict[str, Any]], custom: list[dict[str, Any]], deleted_defaults: list[str]) -> None:
    target = _user_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "overrides": overrides,
        "custom": custom,
        "deleted_defaults": deleted_defaults,
    }
    with target.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)


def _load_user_state() -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]], list[str]]:
    target = _user_path()
    if not target.exists():
        return {}, [], []
    with target.open("r", encoding="utf-8") as fh:
        raw = json.load(fh)
    if not isinstance(raw, dict):
        return {}, [], []
    overrides = raw.get("overrides") if isinstance(raw.get("overrides"), dict) else {}
    custom = raw.get("custom") if isinstance(raw.get("custom"), list) else []
    deleted = raw.get("deleted_defaults") if isinstance(raw.get("deleted_defaults"), list) else []
    return overrides, custom, deleted


def _normalize_id(preset_id: str) -> str:
    cleaned = preset_id.strip().lower()
    if not _PRESET_ID_RE.match(cleaned):
        raise ValueError(
            "Invalid preset_id. Use lowercase letters, digits, underscores, or hyphens (1-64 chars)."
        )
    return cleaned


def _validate_preset_fields(data: dict[str, Any], preset_id: str, is_default: bool) -> dict[str, Any]:
    fmt = str(data.get("format", "JPEG")).upper()
    if fmt not in {"JPEG", "PNG", "WEBP", "PDF"}:
        raise ValueError("Preset format must be one of JPEG, PNG, WEBP, or PDF.")

    min_kb = data.get("min_kb")
    max_kb = data.get("max_kb")
    if min_kb is not None and max_kb is not None and float(min_kb) > float(max_kb):
        raise ValueError("min_kb cannot be greater than max_kb.")

    return {
        "id": preset_id,
        "name": str(data.get("name", preset_id)).strip() or preset_id,
        "portal": str(data.get("portal", "Custom")).strip() or "Custom",
        "doc_type": str(data.get("doc_type", "custom")).strip().lower() or "custom",
        "format": fmt,
        "width": int(data["width"]) if data.get("width") is not None else None,
        "height": int(data["height"]) if data.get("height") is not None else None,
        "min_kb": float(min_kb) if min_kb is not None else None,
        "max_kb": float(max_kb) if max_kb is not None else None,
        "dpi": int(data["dpi"]) if data.get("dpi") is not None else None,
        "subsampling": int(data["subsampling"]) if data.get("subsampling") is not None else None,
        "editable": True,
        "is_default": is_default,
        "template_note": str(data.get("template_note", "")).strip(),
    }


def list_presets() -> list[dict[str, Any]]:
    """Return merged list of bundled templates (with user overrides) + custom presets."""
    defaults = _load_json_list(_default_path())
    overrides, custom, deleted_defaults = _load_user_state()
    deleted_set = set(deleted_defaults)

    merged: list[dict[str, Any]] = []
    for item in defaults:
        pid = item.get("id")
        if not pid or pid in deleted_set:
            continue
        if pid in overrides:
            merged_item = {**item, **overrides[pid], "id": pid, "is_default": True, "editable": True}
            merged.append(merged_item)
        else:
            merged.append(item)

    merged.extend(custom)
    return merged


def create_preset(data: dict[str, Any]) -> dict[str, Any]:
    """Create a new custom user preset."""
    raw_id = data.get("id") or data.get("name", "")
    slug = re.sub(r"[^a-z0-9_-]+", "_", str(raw_id).strip().lower()).strip("_")[:64]
    pid = _normalize_id(slug)

    defaults = {item["id"] for item in _load_json_list(_default_path()) if "id" in item}
    overrides, custom, deleted_defaults = _load_user_state()
    existing_custom_ids = {item["id"] for item in custom if "id" in item}

    if pid in defaults and pid not in deleted_defaults:
        raise ValueError(f"Preset '{pid}' already exists as a default template. Use PUT to edit it.")
    if pid in existing_custom_ids:
        raise ValueError(f"Custom preset '{pid}' already exists. Use PUT to edit it.")

    preset = _validate_preset_fields(data, pid, is_default=False)
    custom.append(preset)
    _save_user_state(overrides, custom, deleted_defaults)
    return preset


def update_preset(preset_id: str, data: dict[str, Any]) -> dict[str, Any]:
    """Update a default template (stored as user override) or a custom preset."""
    pid = _normalize_id(preset_id)
    defaults_map = {item["id"]: item for item in _load_json_list(_default_path()) if "id" in item}
    overrides, custom, deleted_defaults = _load_user_state()

    if pid in defaults_map and pid not in deleted_defaults:
        base = {**defaults_map[pid], **overrides.get(pid, {})}
        updated = _validate_preset_fields({**base, **data}, pid, is_default=True)
        overrides[pid] = updated
        _save_user_state(overrides, custom, deleted_defaults)
        return updated

    for idx, item in enumerate(custom):
        if item.get("id") == pid:
            updated = _validate_preset_fields({**item, **data}, pid, is_default=False)
            custom[idx] = updated
            _save_user_state(overrides, custom, deleted_defaults)
            return updated

    raise KeyError(f"Preset '{pid}' not found.")


def delete_preset(preset_id: str) -> bool:
    """Delete a custom preset or hide a default template for this user."""
    pid = _normalize_id(preset_id)
    defaults = {item["id"] for item in _load_json_list(_default_path()) if "id" in item}
    overrides, custom, deleted_defaults = _load_user_state()

    new_custom = [item for item in custom if item.get("id") != pid]
    if len(new_custom) != len(custom):
        _save_user_state(overrides, new_custom, deleted_defaults)
        return True

    if pid in defaults and pid not in deleted_defaults:
        overrides.pop(pid, None)
        deleted_defaults.append(pid)
        _save_user_state(overrides, custom, deleted_defaults)
        return True

    return False


def reset_presets() -> list[dict[str, Any]]:
    """Reset all modified/deleted templates and remove user overrides/custom presets."""
    target = _user_path()
    if target.exists():
        target.unlink()
    return list_presets()
