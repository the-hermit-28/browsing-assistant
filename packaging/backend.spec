# -*- mode: python ; coding: utf-8 -*-
# PyInstaller --onedir spec for Browsing Assistant local Python backend.
# Build from d:\browsing-assistant\:
#   .\venv\Scripts\pyinstaller.exe --clean --noconfirm packaging\backend.spec

from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent
BACKEND_DIR = ROOT / "backend"

datas = [
    (str(BACKEND_DIR / "data" / "*.json"), "backend/data"),
]

hiddenimports = [
    "keyring.backends.Windows",
    "uvicorn.logging",
    "uvicorn.loops.auto",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan.on",
    "rapidfuzz",
    "cryptography",
    "img2pdf",
    "pymupdf",
    "multipart",
    "config",
    "security",
    "vault",
    "action_registry",
    "presets",
    "doc_tools",
    "form_filler",
    "field_explainer",
    "main",
    "routers",
    "routers.actions",
    "routers.vault",
    "routers.settings",
    "routers.docs",
    "routers.autofill",
]

# Test excluding heavy transitive dependencies pulled in by pymupdf==2.3.
excludes = [
    "onnxruntime",
    "numpy",
    "networkx",
    "pymupdf_layout",
    "pymupdf4llm",
]

a = Analysis(
    [str(BACKEND_DIR / "launcher.py")],
    pathex=[str(BACKEND_DIR)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="browsing-assistant-backend",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="browsing-assistant-backend",
)
