# Browsing Assistant (v1) — India Forms & Local Document Toolkit

A privacy-first, offline-first **Chrome Manifest V3 Extension + local Python FastAPI** assistant tailored for Indian government/exam/admission portals and everyday form filling.

> **Architecture (Option 2 Locked):** Thin Chrome MV3 extension (~20% UI/DOM shell) communicating over `http://127.0.0.1:8000` with a local Python FastAPI backend (~80%+ encryption, matching, glossary, presets, and document processing logic).

---

## Features (v1)

- **Floating Bottom-Right Scan Button (Shadow DOM, top-frame only):** Collapsible and draggable. Clicking **Scan** reads registered actions from `/api/actions` and shows **only `Autofill`** in v1.
- **Feature A — Smart Form Autofill & Field Explainer:**
  - Detects visible `input`, `textarea`, `select`, `radio`, `checkbox`, and `input[type="file"]` inside `<div>`-based SPA forms and nested `<iframe>`s (`all_frames: true`).
  - Metadata-only extraction (never reads existing user values). Hard-skips `password`, `hidden`, `OTP`, `ATM PIN`, `MPIN`, `CVV`, and `CAPTCHA` while **allowing** address `PIN Code` / `Postal Code`.
  - **Tiered offline matching:** Tier 1 (exact + curated Indian synonym rules) → Tier 2 (**RapidFuzz** 4.x fuzzy matching) → pluggable Tier 3 semantic hook (FastEmbed/ONNX intentionally skipped in v1 to avoid 50–150+ MB bloat).
  - **Strict safety:** Cross-field guards (`Father's Name` never fills `full_name`), date/gender/uppercase formatting, SPA-safe native prototype setters, **Undo Fill**, green/amber review highlights, and **never auto-submits**.
  - **Field Explainer:** Offline Indian-portal glossary first (*Domicile*, *Non-Creamy Layer*, *Aadhaar VID*, *IFSC Code*, *APAAR ID*, etc.). Optional Gemini REST fallback (`gemini-3.5-flash-lite`, `x-goog-api-key` header) runs **only on explicit user click** after regex-scrubbing emails, URLs, PAN, IFSC, phone numbers, and long/grouped digits.
  - **Smart Docs Bridge:** File inputs (`Upload Signature`, `Upload Photo`) display a **Prepare in Docs →** button that opens the Docs tab with the matching editable preset pre-selected.
- **Feature B — Local Document Tools (100% Local Python, Zero External APIs):**
  - Crop, resize, `RGBA`/`LA`/`P` white-background flattening, format convert (**Pillow 13**), `ImageOps.exif_transpose()` before cropping, exact `[min_kb, max_kb]` target ranges, `subsampling=0` for crisp signatures, optional DPI metadata, and PNG palette quantization.
  - Lossless image(s)-to-PDF (**img2pdf** with `Rotation.ifvalid`, auto-flattening WebP/alpha).
  - PDF size reducer (**PyMuPDF 2.3**) using iterative `(dpi_threshold, dpi_target, quality)` `rewrite_images()` passes + `save(garbage=4, deflate=1, use_objstms=True)`, encrypted-PDF HTTP 400 error handling, digital-signature warning, and untouched-original fallback if compression enlarges the file.
  - Editable starter templates (**SSC, UPSC, NEET UG, PAN**) clearly labeled as editable + **Custom Mode**.
- **Encrypted Local Vault:** SQLite (`WAL`) with **Fernet** encryption (`cryptography`). Encryption key, local `X-Assistant-Token`, and optional Gemini API key live in **Windows Credential Manager** (`keyring`).

> **Vault Backup Warning:** Because the Fernet key lives in **Windows Credential Manager**, copying `%LOCALAPPDATA%\BrowsingAssistant\vault.db` alone to another laptop **cannot** decrypt your data.

---

## Mode 1: Dev / College Viva Setup

### 1. Start the Local Python Backend
From inside `d:\browsing-assistant\backend\`:
```powershell
..\venv\Scripts\python.exe -m uvicorn main:app --reload
```
Or launch both backend + mock form server with the helper script:
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start_viva.ps1 -WithMockForms
```
Copy the printed **`X-Assistant-Token`** from the terminal.

### 2. Inspect Live API Docs (Swagger UI)
Open `http://127.0.0.1:8000/docs` → click **Authorize** → paste `X-Assistant-Token`.

### 3. Load Dummy Demo Data (Recommended for Projector Demos)
> **Warning:** `seed_demo_vault.py` writes fictional sample data (`Aarav Sharma`, dummy IDs) and will overwrite matching keys already stored in your local vault. Run it only for demo/testing, not over real personal data.
```powershell
.\venv\Scripts\python.exe scripts\seed_demo_vault.py
```

### 4. Load the Chrome Extension (Unpacked)
1. Open `chrome://extensions` → enable **Developer mode**.
2. Click **Load unpacked** → select `d:\browsing-assistant\extension\`.
3. Confirm the pinned extension ID is **`gigkglojfecaefbifahlifboeeijnkbi`**.
4. Click the extension icon to open the Side Panel → **Settings** tab → paste `X-Assistant-Token` → click **Save Token**.

### 5. Run Tests
```powershell
# Isolated unit & edge-case suite (26 tests, 100% offline/mocked)
.\venv\Scripts\python.exe -m pytest -v

# Real local keyring + CORS preflight smoke test
.\venv\Scripts\python.exe tests\integration_smoke.py
```

---

## Mode 2: End-User Windows Installer (Verified Packaging)

- **PyInstaller `--onedir` build:**
  ```powershell
  .\venv\Scripts\pyinstaller.exe --clean --noconfirm packaging\backend.spec
  ```
  - Verified output: `dist\browsing-assistant-backend\browsing-assistant-backend.exe` (**186.09 MB** folder).
  - Heavy transitive dependencies of `pymupdf==2.3` (`onnxruntime`, `numpy`, `networkx`, `pymupdf_layout`, `pymupdf4llm`) are **cleanly excluded** in `packaging/backend.spec` and verified via compiled `.exe` smoke tests (4506.8 KB scanned PDF → 214.2 KB).
  - GUI launcher (`backend/launcher.py`) provides a lightweight `tkinter` window with **Copy `X-Assistant-Token`**, **Open Swagger /docs**, port-in-use warning, and **Stop Backend & Exit** (plus `--headless` and `--show-token` CLI flags).
- **Inno Setup 7 (64-bit) installer script:** [`packaging/installer.iss`](file:///d:/browsing-assistant/packaging/installer.iss)
  - Uses `ArchitecturesAllowed=x64compatible`, `ArchitecturesInstallIn64BitMode=x64compatible`, `DefaultDirName={autopf}\BrowsingAssistant`, and `PrivilegesRequired=lowest`.
  - Bundles both `dist\browsing-assistant-backend\*` and `extension\*`, stops any running `.exe` before upgrade/uninstall, and leaves `%LOCALAPPDATA%\BrowsingAssistant\` intact on uninstall.
  - **To compile the installer (when Inno Setup 7 is installed):**
    ```powershell
    winget install -e --id JRSoftware.InnoSetup.7
    "C:\Program Files\Inno Setup 7\ISCC.exe" packaging\installer.iss
    ```
    Output lands in `Output\BrowsingAssistant-Setup-1.0.0-x64.exe`.
- **SmartScreen & Extension Notes:**
  - Unsigned PyInstaller `.exe` files may trigger a Windows Defender SmartScreen warning on other PCs (expected for student/course builds without a code-signing certificate).
  - Chrome blocks silent sideloading of third-party `.crx` files outside the Chrome Web Store. For local installs, load the bundled `extension/` folder via `chrome://extensions` → **Developer mode** → **Load unpacked** (strip `"key"` from `extension/manifest.json` before any Chrome Web Store upload).
- User-writable data always lives in `%LOCALAPPDATA%\BrowsingAssistant\` (`vault.db`, `presets_user.json`, `logs/assistant.log`).

---

## Open Windows for Deferred Feature C (Website Guidance)

1. **FastAPI `APIRouter` plugins (`backend/main.py`):** Drop in `routers/guidance.py` and mount with 2 lines.
2. **Action Registry (`backend/action_registry.py`):** Register `"guide"` alongside `"autofill"` — the floating Scan button updates automatically.
3. **Side Panel Tab Config (`extension/sidepanel/app.js`):** Add one entry to `TAB_CONFIG` to add a `"Guide"` tab.

---

## Research & Design References (Report / Viva Notes)

- **FormFactory** (`arXiv:2506.01520`, ACM MM 2025): Interactive benchmark of 40+ realistic HTML forms showing even strong Multimodal LLMs struggled heavily (<5% accuracy). Validates our deterministic **Tier 1 Indian rules + Tier 2 RapidFuzz + human-in-the-loop review** architecture.
- **CommonForms** (WACV 2026, `arXiv:2509.16506`): Large-scale dataset (~59k PDFs, ~480k pages, ~1/3 non-English) framing form-field detection as object detection (text inputs, choice buttons, signatures) with FFDNet detectors. Useful future reference for *scanned non-interactive PDFs*; for v1 web forms, direct DOM inspection is exact, fast, and zero-GPU.
- **FastAPI HTTP vs Chrome Native Messaging:** Chrome Native Messaging imposes a strict **1 MB max response size** (breaking PDFs/images) and requires stdin/stdout framing + Registry setup. Local FastAPI HTTP (`127.0.0.1:8000`) streams multi-MB PDFs cleanly, provides Swagger UI (`/docs`), and mitigates localhost exposure via tight CORS + a `keyring`-backed `X-Assistant-Token`.
