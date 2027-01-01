"""Field Explainer: offline Indian-portal glossary + optional scrubbed Gemini REST fallback.

Privacy guarantee:
- Always checks local glossary_in.json first.
- External Gemini API call happens ONLY when `use_ai_fallback=True`, glossary misses,
  and an API key is saved in Windows Credential Manager (`keyring`).
- NEVER sends vault/profile data — ONLY the regex-scrubbed field label & helper text.
"""

from __future__ import annotations

import json
import os
import re
from functools import lru_cache
from typing import Any, Optional

import httpx
from rapidfuzz import fuzz, process

import config
import security

DEFAULT_GEMINI_MODEL = os.getenv("ASSISTANT_GEMINI_MODEL", "gemini-3.5-flash-lite")
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"
MAX_LABEL_LEN = 250
GLOSSARY_SCORE_CUTOFF = 84

# Regex scrubbers applied BEFORE any external AI call.
_URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PAN_RE = re.compile(r"\b[A-Za-z]{5}\d{4}[A-Za-z]\b")
_IFSC_RE = re.compile(r"\b[A-Za-z]{4}0[A-Za-z0-9]{6}\b")
_INDIAN_PHONE_RE = re.compile(r"(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}\b")
_GROUPED_OR_LONG_DIGITS_RE = re.compile(r"\b(?:\d[\s-]?){6,}\b")


def scrub_label_text(text: str, max_len: int = MAX_LABEL_LEN) -> str:
    """Cap length and strip emails, URLs, PAN, IFSC, phone numbers, and long/grouped digits."""
    if not text:
        return ""
    cleaned = text.strip()[:max_len]
    cleaned = _URL_RE.sub("[REDACTED_URL]", cleaned)
    cleaned = _EMAIL_RE.sub("[REDACTED_EMAIL]", cleaned)
    cleaned = _PAN_RE.sub("[REDACTED_PAN]", cleaned)
    cleaned = _IFSC_RE.sub("[REDACTED_IFSC]", cleaned)
    cleaned = _INDIAN_PHONE_RE.sub("[REDACTED_PHONE]", cleaned)
    cleaned = _GROUPED_OR_LONG_DIGITS_RE.sub("[REDACTED_NUMBER]", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _normalize(text: str) -> str:
    cleaned = (text or "").lower()
    cleaned = re.sub(r"[\*:\.\-_/\\,\(\)\[\]]+", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


@lru_cache(maxsize=1)
def _load_glossary() -> list[dict[str, Any]]:
    path = config.DATA_DIR / "glossary_in.json"
    with path.open("r", encoding="utf-8") as fh:
        raw = json.load(fh)
    return raw if isinstance(raw, list) else []


def _lookup_local_glossary(label: str, helper_text: str = "") -> Optional[dict[str, Any]]:
    entries = _load_glossary()
    lookup: dict[str, dict[str, Any]] = {}
    for entry in entries:
        term_norm = _normalize(entry.get("term", ""))
        if term_norm:
            lookup[term_norm] = entry
        for alias in entry.get("aliases", []):
            alias_norm = _normalize(alias)
            if alias_norm:
                lookup[alias_norm] = entry

    candidates = [_normalize(label)]
    if helper_text:
        candidates.append(_normalize(helper_text))

    # Exact match
    for norm in candidates:
        if norm and norm in lookup:
            item = lookup[norm]
            return {
                "term": item["term"],
                "explanation": item["explanation"],
                "source": "local_glossary",
            }

    # Substring check for common phrases (e.g., "Upload Domicile Certificate")
    for norm in candidates:
        if not norm:
            continue
        for key, item in lookup.items():
            if len(key) >= 4 and re.search(rf"\b{re.escape(key)}\b", norm):
                return {
                    "term": item["term"],
                    "explanation": item["explanation"],
                    "source": "local_glossary",
                }

    # Fuzzy match (RapidFuzz 4.x integer cutoff)
    all_keys = list(lookup.keys())
    for norm in candidates:
        if len(norm) < 3:
            continue
        hit = process.extractOne(
            norm,
            all_keys,
            scorer=fuzz.WRatio,
            score_cutoff=int(GLOSSARY_SCORE_CUTOFF),
        )
        if hit:
            item = lookup[hit[0]]
            return {
                "term": item["term"],
                "explanation": item["explanation"],
                "source": "local_glossary",
            }

    return None


def _extract_gemini_text(payload: dict[str, Any]) -> str:
    """Extract non-thought text parts from a Gemini generateContent response."""
    candidates = payload.get("candidates") or []
    if not candidates:
        return ""
    parts = (candidates[0].get("content") or {}).get("parts") or []
    texts: list[str] = []
    for part in parts:
        if part.get("thought") is True:
            continue
        txt = part.get("text")
        if txt:
            texts.append(str(txt).strip())
    return " ".join(texts).strip()


def _call_gemini_fallback(label: str, helper_text: str, api_key: str, model: str) -> dict[str, Any]:
    scrubbed_label = scrub_label_text(label)
    scrubbed_helper = scrub_label_text(helper_text)

    prompt = (
        "Explain in 1 to 2 simple, beginner-friendly sentences what this Indian "
        "government/college form field is asking for. Do not give legal advice.\n"
        f"Field label: {scrubbed_label}"
    )
    if scrubbed_helper:
        prompt += f"\nHelper note: {scrubbed_helper}"

    url = f"{GEMINI_BASE_URL}/{model}:generateContent"
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": api_key,  # Never pass key in URL query string.
    }
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "maxOutputTokens": 160,
            "temperature": 0.2,
            "thinkingConfig": {"thinkingLevel": "minimal"},
        },
    }

    try:
        resp = httpx.post(url, headers=headers, json=body, timeout=10.0)
    except httpx.TimeoutException:
        return {
            "term": scrubbed_label,
            "explanation": "AI explanation timed out. Please try again later.",
            "source": "error",
            "ai_used": False,
        }
    except httpx.HTTPError:
        return {
            "term": scrubbed_label,
            "explanation": "Could not reach the AI explanation service (offline or network error).",
            "source": "error",
            "ai_used": False,
        }

    if resp.status_code == 401:
        return {
            "term": scrubbed_label,
            "explanation": "Gemini API key was rejected (401). Please update it in Settings.",
            "source": "error",
            "ai_used": False,
        }
    if resp.status_code == 429:
        return {
            "term": scrubbed_label,
            "explanation": "Gemini API rate limit reached (429). Please wait a moment and retry.",
            "source": "error",
            "ai_used": False,
        }
    if resp.status_code == 503:
        return {
            "term": scrubbed_label,
            "explanation": "Gemini service is temporarily unavailable (503). Please retry shortly.",
            "source": "error",
            "ai_used": False,
        }
    if resp.status_code >= 400:
        return {
            "term": scrubbed_label,
            "explanation": f"Gemini returned an error (HTTP {resp.status_code}).",
            "source": "error",
            "ai_used": False,
        }

    text = _extract_gemini_text(resp.json())
    if not text:
        return {
            "term": scrubbed_label,
            "explanation": "No explanation text was returned by Gemini.",
            "source": "error",
            "ai_used": False,
        }

    return {
        "term": scrubbed_label,
        "explanation": text,
        "source": "gemini_fallback",
        "ai_used": True,
        "model": model,
    }


def explain_field(
    label: str,
    helper_text: str = "",
    use_ai_fallback: bool = False,
    model: Optional[str] = None,
) -> dict[str, Any]:
    """Explain a form field using offline glossary first, optional Gemini fallback second."""
    local_hit = _lookup_local_glossary(label, helper_text)
    if local_hit is not None:
        return {**local_hit, "ai_used": False}

    if not use_ai_fallback:
        return {
            "term": label.strip(),
            "explanation": "Not found in the offline glossary. Click 'Explain with AI' to use the optional label-only Gemini fallback.",
            "source": "not_found",
            "ai_used": False,
        }

    api_key = security.get_gemini_api_key()
    if not api_key:
        return {
            "term": label.strip(),
            "explanation": "No Gemini API key is configured. Add one in Settings to enable optional AI explanations.",
            "source": "ai_not_configured",
            "ai_used": False,
        }

    return _call_gemini_fallback(
        label=label,
        helper_text=helper_text,
        api_key=api_key,
        model=(model or DEFAULT_GEMINI_MODEL).strip(),
    )
