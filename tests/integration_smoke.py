"""Real local integration smoke test (manual run, separate from mocked pytest).

Verifies:
1. Real Windows Credential Manager (keyring) persists Fernet key & X-Assistant-Token.
2. Real CORS OPTIONS preflight for the pinned Chrome extension origin exposes
   Content-Disposition, X-Final-KB, and X-Warnings on /api/docs/image/process.
3. Optional live Gemini explanation check ONLY if a key is configured in keyring.

Run from inside d:\\browsing-assistant\\:
    .\\venv\\Scripts\\python.exe tests\\integration_smoke.py
"""

from __future__ import annotations

import sys
from pathlib import Path

from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import config  # noqa: E402
import field_explainer  # noqa: E402
import main as app_main  # noqa: E402
import security  # noqa: E402


def main() -> int:
    print("=== Browsing Assistant Local Integration Smoke Test ===")

    # 1. Real Windows Credential Manager persistence check
    f_key_1 = security.get_or_create_fernet_key()
    f_key_2 = security.get_or_create_fernet_key()
    assert f_key_1 == f_key_2 and len(f_key_1) > 20, "Fernet key did not persist in keyring!"

    tok_1 = security.get_or_create_auth_token()
    tok_2 = security.get_or_create_auth_token()
    assert tok_1 == tok_2 and len(tok_1) > 20, "Auth token did not persist in keyring!"
    print("[PASS] Windows Credential Manager persists Fernet key & X-Assistant-Token.")

    # 2. Real CORS preflight check for pinned Chrome extension origin
    client = TestClient(app_main.app)
    preflight = client.options(
        "/api/docs/image/process",
        headers={
            "Origin": config.PINNED_EXTENSION_ORIGIN,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "X-Assistant-Token",
        },
    )
    assert preflight.status_code == 200, f"Preflight failed: {preflight.status_code}"
    assert preflight.headers.get("access-control-allow-origin") == config.PINNED_EXTENSION_ORIGIN
    print(f"[PASS] CORS preflight allowed for {config.PINNED_EXTENSION_ORIGIN}.")

    # Verify exposed headers are sent on an authenticated response
    health = client.get(
        "/api/health",
        headers={"Origin": config.PINNED_EXTENSION_ORIGIN},
    )
    assert health.status_code == 200
    exposed = health.headers.get("access-control-expose-headers", "").lower()
    for hdr in ("content-disposition", "x-final-kb", "x-warnings"):
        assert hdr in exposed, f"Missing exposed header '{hdr}' in '{exposed}'"
    print("[PASS] CORS expose_headers include Content-Disposition, X-Final-KB, X-Warnings.")

    # 3. Verify unauthenticated call returns 401 and authenticated call returns 200
    unauth = client.get("/api/actions")
    assert unauth.status_code == 401
    auth = client.get("/api/actions", headers={"X-Assistant-Token": tok_1})
    assert auth.status_code == 200
    assert auth.json()["actions"][0]["id"] == "autofill"
    print("[PASS] Auth gate blocks unauthenticated requests (401) and allows valid token (200).")

    # 4. Optional live Gemini fallback (ONLY if key exists in keyring)
    if security.get_gemini_api_key():
        resp = field_explainer.explain_field(
            "Institutional Quota Reference Number",
            use_ai_fallback=True,
        )
        print(f"[INFO] Live Gemini fallback result source={resp.get('source')} ai_used={resp.get('ai_used')}")
    else:
        print("[SKIP] Live Gemini check skipped (no key configured in keyring; 100% offline mode).")

    print("=== Smoke test completed successfully ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
