"""Phase 1 verification tests (isolated temp DB + in-memory keyring mock)."""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import keyring
import pytest
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import config  # noqa: E402
import main as app_main  # noqa: E402
import security  # noqa: E402
import vault as vault_store  # noqa: E402


@pytest.fixture()
def test_env(tmp_path, monkeypatch):
    """Isolate vault.db and keyring secrets inside each test run."""
    store: dict[tuple[str, str], str] = {}

    def fake_get(service: str, username: str):
        return store.get((service, username))

    def fake_set(service: str, username: str, password: str):
        store[(service, username)] = password

    def fake_delete(service: str, username: str):
        if (service, username) not in store:
            raise keyring.errors.PasswordDeleteError("Not found")
        del store[(service, username)]

    monkeypatch.setattr(keyring, "get_password", fake_get)
    monkeypatch.setattr(keyring, "set_password", fake_set)
    monkeypatch.setattr(keyring, "delete_password", fake_delete)

    temp_db = tmp_path / "vault.db"
    temp_log_dir = tmp_path / "logs"
    monkeypatch.setattr(config, "VAULT_DB_PATH", temp_db)
    monkeypatch.setattr(config, "LOG_DIR", temp_log_dir)
    monkeypatch.setattr(config, "LOG_FILE_PATH", temp_log_dir / "assistant.log")

    vault_store.init_db(temp_db)
    token = security.get_or_create_auth_token()

    client = TestClient(app_main.app)
    return client, token, temp_db, temp_log_dir / "assistant.log"


def test_user_data_paths_under_localappdata():
    assert "BrowsingAssistant" in str(config.USER_DATA_DIR)
    assert config.VAULT_DB_PATH.name == "vault.db"
    assert config.USER_PRESETS_PATH.name == "presets_user.json"
    assert config.LOG_FILE_PATH.name == "assistant.log"


def test_health_is_unauthenticated(test_env):
    client, _token, _db, _log = test_env
    res = client.get("/api/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["auth_required"] is True


def test_openapi_exposes_api_key_header(test_env):
    client, _token, _db, _log = test_env
    schema = client.get("/openapi.json").json()
    schemes = schema.get("components", {}).get("securitySchemes", {})
    assert any(
        s.get("type") == "apiKey"
        and s.get("in") == "header"
        and s.get("name") == "X-Assistant-Token"
        for s in schemes.values()
    )


def test_protected_routes_require_valid_token(test_env):
    client, _token, _db, _log = test_env
    for method, url in [
        ("GET", "/api/actions"),
        ("GET", "/api/vault/profile"),
        ("GET", "/api/settings"),
    ]:
        assert client.request(method, url).status_code == 401
        assert (
            client.request(method, url, headers={"X-Assistant-Token": "wrong"}).status_code
            == 401
        )


def test_actions_returns_only_autofill_in_v1(test_env):
    client, token, _db, _log = test_env
    res = client.get("/api/actions", headers={"X-Assistant-Token": token})
    assert res.status_code == 200
    actions = res.json()["actions"]
    assert len(actions) == 1
    assert actions[0]["id"] == "autofill"


def test_vault_crud_encrypts_at_rest_and_never_logs_values(test_env):
    client, token, temp_db, temp_log = test_env
    headers = {"X-Assistant-Token": token}
    secret_name = "RohanSharmaTestValue"
    secret_pan = "ABCDE1234F"

    res = client.put(
        "/api/vault/profile",
        headers=headers,
        json={"fields": {"full_name": secret_name, "pan_number": secret_pan}},
    )
    assert res.status_code == 200
    assert res.json()["saved_count"] == 2

    # Confirm ciphertext only in SQLite file.
    conn = sqlite3.connect(str(temp_db))
    rows = conn.execute("SELECT field_key, value_encrypted FROM profile_fields").fetchall()
    conn.close()
    raw_blob = " ".join(r[1] for r in rows)
    assert secret_name not in raw_blob
    assert secret_pan not in raw_blob

    # Confirm decrypted read works.
    res = client.get("/api/vault/profile", headers=headers)
    assert res.status_code == 200
    assert res.json()["fields"] == {"full_name": secret_name, "pan_number": secret_pan}

    # Confirm delete + 404 on repeat delete.
    res = client.delete("/api/vault/profile/pan_number", headers=headers)
    assert res.status_code == 200
    assert res.json()["deleted"] is True
    assert client.delete("/api/vault/profile/pan_number", headers=headers).status_code == 404

    # Confirm log file (if created) never contains plaintext profile values or auth token.
    if temp_log.exists():
        log_text = temp_log.read_text(encoding="utf-8")
        assert secret_name not in log_text
        assert secret_pan not in log_text
        assert token not in log_text


def test_settings_gemini_key_roundtrip_without_echoing(test_env):
    client, token, _db, _log = test_env
    headers = {"X-Assistant-Token": token}

    res = client.get("/api/settings", headers=headers)
    assert res.status_code == 200
    assert res.json()["gemini_configured"] is False
    assert res.json()["use_ai_fallback_default"] is False

    res = client.put(
        "/api/settings/gemini-key",
        headers=headers,
        json={"api_key": "fake-test-gemini-key"},
    )
    assert res.status_code == 200
    assert res.json() == {"gemini_configured": True}
    assert "fake-test-gemini-key" not in res.text

    res = client.put("/api/settings/gemini-key", headers=headers, json={"api_key": ""})
    assert res.status_code == 200
    assert res.json() == {"gemini_configured": False}
