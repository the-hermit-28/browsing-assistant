"""Phase 3 verification tests (Feature A: Smart Matching & Field Explainer, 100% offline)."""

from __future__ import annotations

import sys
from pathlib import Path

import httpx
import keyring
import pytest
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import config  # noqa: E402
import field_explainer  # noqa: E402
import main as app_main  # noqa: E402
import security  # noqa: E402
import vault as vault_store  # noqa: E402


@pytest.fixture()
def phase3_env(tmp_path, monkeypatch):
    store: dict[tuple[str, str], str] = {}

    monkeypatch.setattr(keyring, "get_password", lambda s, u: store.get((s, u)))
    monkeypatch.setattr(keyring, "set_password", lambda s, u, p: store.__setitem__((s, u), p))
    monkeypatch.setattr(keyring, "delete_password", lambda s, u: store.pop((s, u), None))

    db_path = tmp_path / "vault.db"
    monkeypatch.setattr(config, "VAULT_DB_PATH", db_path)
    monkeypatch.setattr(config, "USER_PRESETS_PATH", tmp_path / "presets_user.json")

    vault_store.init_db(db_path)
    vault_store.upsert_fields(
        {
            "full_name": "Rohan Sharma",
            "dob": "2004-08-15",
            "gender": "Male",
            "pincode": "110001",
            "email": "rohan.sharma@example.com",
        },
        db_path=db_path,
    )

    token = security.get_or_create_auth_token()
    client = TestClient(app_main.app)
    headers = {"X-Assistant-Token": token}
    return client, headers


def test_tier1_exact_and_synonyms(phase3_env):
    client, headers = phase3_env
    res = client.post(
        "/api/autofill/match",
        headers=headers,
        json={
            "fields": [
                {"field_id": "f1", "label": "Candidate Name *"},
                {"field_id": "f2", "label": "Applicant Name (required)"},
                {"field_id": "f3", "label": "DOB", "placeholder": "DD/MM/YYYY"},
                {"field_id": "f4", "label": "PIN Code"},
            ]
        },
    )
    assert res.status_code == 200
    by_id = {r["field_id"]: r for r in res.json()["results"]}
    assert by_id["f1"]["value"] == "Rohan Sharma"
    assert by_id["f1"]["tier"] == "tier1_exact"
    assert by_id["f2"]["value"] == "Rohan Sharma"
    assert by_id["f3"]["value"] == "15/08/2004"
    assert by_id["f4"]["value"] == "110001"


def test_tier2_rapidfuzz_typos(phase3_env):
    client, headers = phase3_env
    res = client.post(
        "/api/autofill/match",
        headers=headers,
        json={
            "fields": [
                {"field_id": "t1", "label": "Appl. Name"},
                {"field_id": "t2", "label": "Dt. of Birth", "type": "date"},
                {"field_id": "t3", "label": "Pin-Code"},
            ]
        },
    )
    assert res.status_code == 200
    by_id = {r["field_id"]: r for r in res.json()["results"]}
    assert by_id["t1"]["matched_key"] == "full_name"
    assert by_id["t1"]["value"] == "Rohan Sharma"
    assert by_id["t2"]["value"] == "2004-08-15"  # HTML type="date" stays YYYY-MM-DD
    assert by_id["t3"]["value"] == "110001"


def test_hard_blocklist_vs_address_pincode(phase3_env):
    client, headers = phase3_env
    res = client.post(
        "/api/autofill/match",
        headers=headers,
        json={
            "fields": [
                {"field_id": "b1", "label": "Enter OTP", "name": "otp_code"},
                {"field_id": "b2", "label": "ATM PIN"},
                {"field_id": "b3", "label": "Enter Captcha"},
                {"field_id": "b4", "label": "Account Password", "type": "password"},
                {"field_id": "ok1", "label": "Postal PIN Code"},
            ]
        },
    )
    assert res.status_code == 200
    by_id = {r["field_id"]: r for r in res.json()["results"]}
    for bid in ("b1", "b2", "b3", "b4"):
        assert by_id[bid]["status"] == "skipped"
        assert by_id[bid]["value"] is None
        assert by_id[bid]["tier"] == "blocked"
    assert by_id["ok1"]["status"] == "matched"
    assert by_id["ok1"]["value"] == "110001"


def test_no_cross_field_confusion_and_unsaved_left_blank(phase3_env):
    client, headers = phase3_env
    res = client.post(
        "/api/autofill/match",
        headers=headers,
        json={
            "fields": [
                {"field_id": "fn1", "label": "Father's Name"},
                {"field_id": "mn1", "label": "Mother's Name"},
                {"field_id": "sc1", "label": "School Name"},
            ]
        },
    )
    assert res.status_code == 200
    by_id = {r["field_id"]: r for r in res.json()["results"]}
    # Must NEVER match full_name!
    assert by_id["fn1"]["matched_key"] != "full_name"
    assert by_id["fn1"]["value"] is None
    assert by_id["mn1"]["matched_key"] != "full_name"
    assert by_id["mn1"]["value"] is None
    # Unsaved school_name must stay blank.
    assert by_id["sc1"]["status"] == "skipped"
    assert by_id["sc1"]["value"] is None


def test_date_formatting_and_select_radio_matching(phase3_env):
    client, headers = phase3_env
    res = client.post(
        "/api/autofill/match",
        headers=headers,
        json={
            "fields": [
                {"field_id": "d1", "label": "Date of Birth", "placeholder": "YYYY-MM-DD"},
                {"field_id": "d2", "label": "Date of Birth", "placeholder": "DD-MM-YYYY"},
                {
                    "field_id": "g1",
                    "tag": "select",
                    "label": "Gender",
                    "options": [
                        {"value": "F", "label": "Female"},
                        {"value": "M", "label": "Male"},
                    ],
                },
                {
                    "field_id": "g2",
                    "type": "radio",
                    "label": "Gender",
                    "options": [
                        {"value": "M", "label": "M"},
                        {"value": "F", "label": "F"},
                    ],
                },
                {
                    "field_id": "u1",
                    "label": "Candidate Name (IN BLOCK LETTERS)",
                },
            ]
        },
    )
    assert res.status_code == 200
    by_id = {r["field_id"]: r for r in res.json()["results"]}
    assert by_id["d1"]["value"] == "2004-08-15"
    assert by_id["d2"]["value"] == "15-08-2004"
    assert by_id["g1"]["value"] == "M"
    assert by_id["g2"]["value"] == "M"
    assert by_id["u1"]["value"] == "ROHAN SHARMA"


def test_file_input_triggers_docs_bridge(phase3_env):
    client, headers = phase3_env
    res = client.post(
        "/api/autofill/match",
        headers=headers,
        json={
            "fields": [
                {"field_id": "up1", "type": "file", "label": "Upload SSC Signature"},
                {"field_id": "up2", "type": "file", "label": "Upload NEET Passport Photo"},
            ]
        },
    )
    assert res.status_code == 200
    by_id = {r["field_id"]: r for r in res.json()["results"]}
    assert by_id["up1"]["status"] == "docs_bridge"
    assert by_id["up1"]["value"] is None
    assert by_id["up1"]["suggested_preset_id"] == "ssc_signature"
    assert by_id["up2"]["suggested_preset_id"] == "neet_photo"


def test_glossary_hit_skips_gemini_even_when_fallback_enabled(phase3_env, monkeypatch):
    client, headers = phase3_env
    security.set_gemini_api_key("dummy-key-123")

    called = {"count": 0}

    def fake_post(*args, **kwargs):
        called["count"] += 1
        raise AssertionError("Gemini should NOT be called on a local glossary hit!")

    monkeypatch.setattr(httpx, "post", fake_post)

    res = client.post(
        "/api/explainer/explain",
        headers=headers,
        json={"label": "Non-Creamy Layer Certificate", "use_ai_fallback": True},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["source"] == "local_glossary"
    assert body["ai_used"] is False
    assert called["count"] == 0


def test_scrubber_strips_sensitive_tokens_and_uses_header_key(phase3_env, monkeypatch):
    client, headers = phase3_env
    api_key = "test-gemini-secret-key"
    security.set_gemini_api_key(api_key)

    captured = {}

    class FakeResp:
        status_code = 200

        def json(self):
            return {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"thought": True, "text": "Internal thought to ignore"},
                                {"text": "This asks for your college quota reference code."},
                            ]
                        }
                    }
                ]
            }

    def fake_post(url, headers=None, json=None, timeout=None):
        captured["url"] = url
        captured["headers"] = headers or {}
        captured["body"] = json or {}
        return FakeResp()

    monkeypatch.setattr(httpx, "post", fake_post)

    dirty_label = (
        "Custom Quota Ref email a@b.com taxref ABCDE1234F "
        "branchref SBIN0001234 tel +91 98765 43210 uid 1234 5678 9012"
    )
    scrubbed = field_explainer.scrub_label_text(dirty_label)
    for leaked in ("a@b.com", "ABCDE1234F", "SBIN0001234", "98765 43210", "1234 5678 9012"):
        assert leaked not in scrubbed

    res = client.post(
        "/api/explainer/explain",
        headers=headers,
        json={"label": dirty_label, "use_ai_fallback": True},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["source"] == "gemini_fallback"
    assert data["ai_used"] is True
    assert "Internal thought" not in data["explanation"]

    # API key must be in x-goog-api-key header, NEVER in URL query string.
    assert "?key=" not in captured["url"]
    assert captured["headers"].get("x-goog-api-key") == api_key
    assert "gemini-3.5-flash-lite" in captured["url"]

    sent_prompt = captured["body"]["contents"][0]["parts"][0]["text"]
    for leaked in ("a@b.com", "ABCDE1234F", "SBIN0001234", "98765 43210", "1234 5678 9012"):
        assert leaked not in sent_prompt


def test_gemini_error_handling_429_503_timeout(phase3_env, monkeypatch):
    client, headers = phase3_env
    security.set_gemini_api_key("test-gemini-secret-key")

    class StatusResp:
        def __init__(self, code):
            self.status_code = code

        def json(self):
            return {}

    monkeypatch.setattr(httpx, "post", lambda *a, **k: StatusResp(429))
    r429 = field_explainer.explain_field("Unknown Obscure Field XYZ", use_ai_fallback=True)
    assert r429["source"] == "error"
    assert "429" in r429["explanation"]

    monkeypatch.setattr(httpx, "post", lambda *a, **k: StatusResp(503))
    r503 = field_explainer.explain_field("Unknown Obscure Field XYZ", use_ai_fallback=True)
    assert r503["source"] == "error"
    assert "503" in r503["explanation"]

    def raise_timeout(*a, **k):
        raise httpx.TimeoutException("timed out")

    monkeypatch.setattr(httpx, "post", raise_timeout)
    rt = field_explainer.explain_field("Unknown Obscure Field XYZ", use_ai_fallback=True)
    assert rt["source"] == "error"
    assert "timed out" in rt["explanation"].lower()
