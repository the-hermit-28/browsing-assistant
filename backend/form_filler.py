"""Tiered offline-first form field matcher & format adapter (Feature A).

Matching pipeline:
  Tier 1 -> Exact + curated Indian portal synonym rules (synonyms_in.json)
  Tier 2 -> RapidFuzz 4.x fuzzy string matching (strict integer cutoffs)
  Tier 3 -> Optional pluggable semantic matcher hook (returns None in v1)
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from functools import lru_cache
from typing import Any, Callable, Optional

from rapidfuzz import fuzz, process

import config
import presets as preset_store
import vault as vault_store

# Confidence threshold for accepting a Tier 2 fuzzy match (0-100).
FUZZY_SCORE_CUTOFF = 82

# Defense-in-depth server-side blocklist.
# Address "PIN Code" / "Pincode" / "Postal Code" is EXPLICITLY allowed.
_BLOCKED_TYPES = {"password", "hidden"}
_BLOCKED_KEYWORDS_RE = re.compile(
    r"\b("
    r"otp|one[\s-]*time[\s-]*password|"
    r"captcha|recaptcha|hcaptcha|security[\s-]*code|verification[\s-]*code|"
    r"cvv|cvc|"
    r"atm[\s-]*pin|mpin|tpin|upi[\s-]*pin|security[\s-]*pin|login[\s-]*pin|transaction[\s-]*pin|card[\s-]*pin|"
    r"password|passcode"
    r")\b",
    re.IGNORECASE,
)

# Relative/secondary name guards so they NEVER cross-match to full_name.
_RELATIVE_NAME_KEYS = {
    "father": "father_name",
    "mother": "mother_name",
    "guardian": "guardian_name",
    "spouse": "spouse_name",
    "husband": "spouse_name",
    "wife": "spouse_name",
}

_ADDRESS_SCOPE_GUARDS = {
    "permanent": "permanent_address",
    "correspondence": "correspondence_address",
    "mailing": "correspondence_address",
    "present": "correspondence_address",
    "communication": "correspondence_address",
    "current": "correspondence_address",
    "temporary": "correspondence_address",
}

_GENDER_SYNONYMS = {
    "male": {"male", "m", "boy", "man"},
    "female": {"female", "f", "girl", "woman"},
    "other": {"other", "o", "transgender", "third gender", "tg", "non-binary"},
}

# Optional pluggable Tier 3 hook (FastEmbed/ONNX intentionally skipped in v1).
Tier3Matcher = Callable[[str, list[str]], Optional[tuple[str, float]]]
_tier3_hook: Optional[Tier3Matcher] = None


def register_tier3_matcher(hook: Optional[Tier3Matcher]) -> None:
    """Extension hook to plug in a future Tier 3 semantic matcher."""
    global _tier3_hook
    _tier3_hook = hook


def _normalize_text(text: str) -> str:
    """Lowercase and strip form noise (*, :, required markers, extra punctuation)."""
    cleaned = (text or "").lower()
    cleaned = re.sub(r"\((?:required|mandatory|optional|\*)\)", " ", cleaned)
    cleaned = re.sub(r"\b(?:required|mandatory|optional)\b", " ", cleaned)
    cleaned = re.sub(r"[\*:\.\-_/\\,\(\)\[\]\"']+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


@lru_cache(maxsize=1)
def _load_synonyms() -> dict[str, list[str]]:
    path = config.DATA_DIR / "synonyms_in.json"
    with path.open("r", encoding="utf-8") as fh:
        raw = json.load(fh)
    return raw if isinstance(raw, dict) else {}


def _build_synonym_index() -> tuple[dict[str, str], list[str]]:
    """Build normalized phrase -> vault_key lookup map + list of all phrases."""
    synonyms = _load_synonyms()
    exact_map: dict[str, str] = {}
    for key, phrases in synonyms.items():
        norm_key = _normalize_text(key.replace("_", " "))
        exact_map[norm_key] = key
        exact_map[key.lower()] = key
        for phrase in phrases:
            norm_phrase = _normalize_text(phrase)
            if norm_phrase:
                exact_map[norm_phrase] = key
    return exact_map, list(exact_map.keys())


def _is_blocked_field(field_meta: dict[str, Any]) -> Optional[str]:
    """Return a skip reason if the field is security-sensitive and must never be filled."""
    ftype = str(field_meta.get("type", "")).strip().lower()
    if ftype in _BLOCKED_TYPES:
        return f"Blocked input type ({ftype})"

    combined = " ".join(
        str(field_meta.get(k, "") or "")
        for k in ("label", "name", "id", "placeholder", "aria_label", "helper_text", "autocomplete")
    )
    if str(field_meta.get("autocomplete", "")).strip().lower() == "one-time-code":
        return "Blocked OTP / one-time-code field"

    if _BLOCKED_KEYWORDS_RE.search(combined):
        return "Blocked sensitive/security field (OTP/PIN/CAPTCHA/Password)"
    return None


def _is_address_pin_field(text_norm: str) -> bool:
    return any(
        token in text_norm
        for token in ("pin code", "pincode", "postal code", "zip code", "postal pin", "area pin")
    ) or text_norm == "pin"


def _violates_cross_field_guard(candidate_key: str, text_norm: str) -> bool:
    """Prevent Father's/Mother's/Guardian/Spouse names from matching full_name,
    and keep Permanent vs Correspondence addresses distinct."""
    words = set(text_norm.split())
    if candidate_key == "full_name":
        if words.intersection(_RELATIVE_NAME_KEYS.keys()):
            return True
    if candidate_key in _RELATIVE_NAME_KEYS.values():
        # Must actually mention the matching relative keyword (or spouse alias).
        matching_words = {w for w, target in _RELATIVE_NAME_KEYS.items() if target == candidate_key}
        if not words.intersection(matching_words):
            return True
    if candidate_key == "permanent_address":
        if any(w in words for w in ("correspondence", "mailing", "present", "communication", "current", "temporary")):
            return True
    if candidate_key == "correspondence_address":
        if "permanent" in words:
            return True
    return False


def _match_tier1_or_tier2(
    field_meta: dict[str, Any],
    exact_map: dict[str, str],
    phrases: list[str],
    available_keys: list[str],
) -> tuple[Optional[str], int, str]:
    """Return (vault_key_or_none, confidence_0_to_100, tier_used)."""
    # Prioritize human-facing label clues first.
    clues_raw = [
        field_meta.get("label"),
        field_meta.get("aria_label"),
        field_meta.get("placeholder"),
        field_meta.get("name"),
        field_meta.get("id"),
        field_meta.get("helper_text"),
    ]
    candidates = [_normalize_text(str(c)) for c in clues_raw if c and str(c).strip()]
    if not candidates:
        return None, 0, "none"

    primary_norm = candidates[0]

    # --- Tier 1: Exact + Curated Indian Synonym Rules ---
    for norm in candidates:
        if norm in exact_map:
            key = exact_map[norm]
            if not _violates_cross_field_guard(key, norm):
                return key, 100, "tier1_exact"
        if _is_address_pin_field(norm):
            return "pincode", 100, "tier1_exact"

    # --- Tier 2: RapidFuzz 4.x Fuzzy Matching ---
    best_key: Optional[str] = None
    best_score = 0

    for norm in candidates:
        # Short strings like "id" or "no" are too ambiguous for fuzzy matching.
        if len(norm) < 3:
            continue
        match = process.extractOne(
            norm,
            phrases,
            scorer=fuzz.WRatio,
            score_cutoff=int(FUZZY_SCORE_CUTOFF),
        )
        if not match:
            continue
        matched_phrase, score, _idx = match
        score_int = int(round(score))
        candidate_key = exact_map[matched_phrase]
        if _violates_cross_field_guard(candidate_key, norm):
            continue
        if score_int > best_score:
            best_score = score_int
            best_key = candidate_key

    if best_key is not None:
        return best_key, best_score, "tier2_rapidfuzz"

    # --- Tier 3: Optional Pluggable Semantic Matcher Hook (returns None in v1) ---
    if _tier3_hook is not None and primary_norm:
        tier3 = _tier3_hook(primary_norm, available_keys)
        if tier3 is not None:
            t3_key, t3_score = tier3
            if not _violates_cross_field_guard(t3_key, primary_norm):
                return t3_key, int(round(t3_score)), "tier3_semantic"

    return None, 0, "none"


def _parse_date_flexible(raw: str) -> Optional[datetime]:
    val = raw.strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(val, fmt)
        except ValueError:
            continue
    return None


def _adapt_date(value: str, field_meta: dict[str, Any]) -> str:
    parsed = _parse_date_flexible(value)
    if parsed is None:
        return value

    ftype = str(field_meta.get("type", "")).lower()
    if ftype == "date":
        return parsed.strftime("%Y-%m-%d")

    hint = " ".join(
        str(field_meta.get(k, "") or "")
        for k in ("placeholder", "helper_text", "label", "aria_label")
    ).lower()

    if "yyyy-mm-dd" in hint or "yyyy/mm/dd" in hint:
        return parsed.strftime("%Y-%m-%d")
    if "dd-mm-yyyy" in hint:
        return parsed.strftime("%d-%m-%Y")
    if "dd/mm/yyyy" in hint or "dd/mm/yy" in hint:
        return parsed.strftime("%d/%m/%Y")
    if "mm/dd/yyyy" in hint:
        return parsed.strftime("%m/%d/%Y")

    # Default Indian portal convention when no format hint is given.
    return parsed.strftime("%d/%m/%Y")


def _match_option(
    vault_key: str,
    value: str,
    options: list[dict[str, str]],
) -> Optional[str]:
    """Match a stored profile value against <select> or radio options.

    Returns the option's `value` attribute if matched unambiguously, else None.
    """
    val_norm = _normalize_text(value)
    if not val_norm or not options:
        return None

    # 1. Exact value or label match.
    for opt in options:
        opt_val = str(opt.get("value", ""))
        opt_label = str(opt.get("label", opt_val))
        if _normalize_text(opt_val) == val_norm or _normalize_text(opt_label) == val_norm:
            return opt_val

    # 2. Gender synonym equivalence (e.g., Male <-> M).
    if vault_key == "gender":
        canonical = None
        for g_key, g_set in _GENDER_SYNONYMS.items():
            if val_norm in g_set:
                canonical = g_key
                break
        if canonical:
            allowed_forms = _GENDER_SYNONYMS[canonical]
            for opt in options:
                opt_val = str(opt.get("value", ""))
                opt_label = str(opt.get("label", opt_val))
                if (
                    _normalize_text(opt_val) in allowed_forms
                    or _normalize_text(opt_label) in allowed_forms
                ):
                    return opt_val

    # 3. Clean fuzzy match against option labels (strict threshold).
    label_to_val = {
        _normalize_text(str(opt.get("label", opt.get("value", "")))): str(opt.get("value", ""))
        for opt in options
        if _normalize_text(str(opt.get("label", opt.get("value", ""))))
    }
    if label_to_val:
        hit = process.extractOne(
            val_norm,
            list(label_to_val.keys()),
            scorer=fuzz.ratio,
            score_cutoff=88,
        )
        if hit:
            return label_to_val[hit[0]]

    return None


def _suggest_docs_preset(field_meta: dict[str, Any]) -> Optional[str]:
    """Suggest the best matching editable preset ID for a file-upload input."""
    text = _normalize_text(
        " ".join(
            str(field_meta.get(k, "") or "")
            for k in ("label", "name", "id", "helper_text", "aria_label")
        )
    )
    available = preset_store.list_presets()
    available_ids = {p["id"] for p in available}

    is_sig = any(w in text for w in ("signature", "sign", "sig"))
    is_photo = any(w in text for w in ("photo", "photograph", "passport", "picture", "image"))

    for portal_prefix in ("ssc", "upsc", "neet", "pan"):
        if portal_prefix in text:
            if is_sig and f"{portal_prefix}_signature" in available_ids:
                return f"{portal_prefix}_signature"
            if is_photo and f"{portal_prefix}_photo" in available_ids:
                return f"{portal_prefix}_photo"

    if is_sig and "ssc_signature" in available_ids:
        return "ssc_signature"
    if is_photo and "neet_photo" in available_ids:
        return "neet_photo"
    return available[0]["id"] if available else None


def _format_value(vault_key: str, raw_value: str, field_meta: dict[str, Any]) -> tuple[Optional[str], Optional[str]]:
    """Adapt stored value for target input type/options/casing.

    Returns (formatted_value_or_none, skip_reason_or_none).
    """
    value = raw_value.strip()
    tag = str(field_meta.get("tag", "input")).lower()
    ftype = str(field_meta.get("type", "text")).lower()
    options = field_meta.get("options") or []

    if tag == "select" or ftype == "radio":
        matched_opt = _match_option(vault_key, value, options)
        if matched_opt is None:
            return None, "No matching dropdown/radio option"
        return matched_opt, None

    if vault_key == "dob" or ftype == "date":
        return _adapt_date(value, field_meta), None

    hint = " ".join(
        str(field_meta.get(k, "") or "")
        for k in ("label", "placeholder", "helper_text")
    ).lower()
    if any(marker in hint for marker in ("block letters", "uppercase", "capital letters", "in caps")):
        value = value.upper()

    return value, None


def match_fields(fields: list[dict[str, Any]], profile_override: Optional[dict[str, str]] = None) -> list[dict[str, Any]]:
    """Match scanned page metadata against saved encrypted vault profile fields.

    Returns per-field decisions with strict blank-field safety (never guesses).
    """
    profile = profile_override if profile_override is not None else vault_store.get_all_fields()
    exact_map, phrases = _build_synonym_index()
    available_keys = list(_load_synonyms().keys())

    results: list[dict[str, Any]] = []

    for meta in fields:
        frame_id = meta.get("frame_id", 0)
        field_id = meta.get("field_id", "")
        ftype = str(meta.get("type", "text")).lower()

        # File upload -> never fill; return Docs bridge suggestion instead.
        if ftype == "file":
            preset_id = _suggest_docs_preset(meta)
            results.append(
                {
                    "frame_id": frame_id,
                    "field_id": field_id,
                    "status": "docs_bridge",
                    "matched_key": None,
                    "value": None,
                    "confidence": 0,
                    "tier": "docs_bridge",
                    "skip_reason": None,
                    "suggested_preset_id": preset_id,
                }
            )
            continue

        block_reason = _is_blocked_field(meta)
        if block_reason:
            results.append(
                {
                    "frame_id": frame_id,
                    "field_id": field_id,
                    "status": "skipped",
                    "matched_key": None,
                    "value": None,
                    "confidence": 0,
                    "tier": "blocked",
                    "skip_reason": block_reason,
                    "suggested_preset_id": None,
                }
            )
            continue

        matched_key, confidence, tier = _match_tier1_or_tier2(
            meta, exact_map, phrases, available_keys
        )

        if matched_key is None:
            results.append(
                {
                    "frame_id": frame_id,
                    "field_id": field_id,
                    "status": "skipped",
                    "matched_key": None,
                    "value": None,
                    "confidence": confidence,
                    "tier": tier,
                    "skip_reason": "No confident match found",
                    "suggested_preset_id": None,
                }
            )
            continue

        raw_value = profile.get(matched_key)
        if not raw_value:
            results.append(
                {
                    "frame_id": frame_id,
                    "field_id": field_id,
                    "status": "skipped",
                    "matched_key": matched_key,
                    "value": None,
                    "confidence": confidence,
                    "tier": tier,
                    "skip_reason": f"Not saved in vault ({matched_key})",
                    "suggested_preset_id": None,
                }
            )
            continue

        formatted_val, format_skip = _format_value(matched_key, raw_value, meta)
        if formatted_val is None:
            results.append(
                {
                    "frame_id": frame_id,
                    "field_id": field_id,
                    "status": "skipped",
                    "matched_key": matched_key,
                    "value": None,
                    "confidence": confidence,
                    "tier": tier,
                    "skip_reason": format_skip or "Format mismatch",
                    "suggested_preset_id": None,
                }
            )
            continue

        results.append(
            {
                "frame_id": frame_id,
                "field_id": field_id,
                "status": "matched",
                "matched_key": matched_key,
                "value": formatted_val,
                "confidence": confidence,
                "tier": tier,
                "skip_reason": None,
                "suggested_preset_id": None,
            }
        )

    return results
