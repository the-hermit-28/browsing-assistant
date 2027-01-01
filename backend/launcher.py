"""Mode 2 Launcher for PyInstaller-packaged Browsing Assistant backend.

Features:
- Safe when compiled with console=False (avoids sys.stdout/stderr None / isatty() crashes).
- Lightweight stdlib tkinter status window with:
    * Running status & localhost URL
    * Copy X-Assistant-Token button (never exposed over HTTP or logged)
    * Friendly error if port 8000 is already in use
    * Clean Stop Backend button
- Supports --headless for automated smoke testing and --show-token for diagnostics.
"""

from __future__ import annotations

import argparse
import io
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

# Ensure backend directory is importable in both source and frozen modes.
_ROOT = Path(__file__).resolve().parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

# Guard against console=False PyInstaller builds where stdout/stderr are None.
if sys.stdout is None:
    sys.stdout = io.StringIO()
if sys.stderr is None:
    sys.stderr = io.StringIO()

import uvicorn  # noqa: E402

import config  # noqa: E402
import main as app_main  # noqa: E402
import security  # noqa: E402
import vault as vault_store  # noqa: E402


def _is_port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((host, port)) == 0


def _build_uvicorn_server(host: str, port: int) -> uvicorn.Server:
    # Disable uvicorn's TTY log formatter so frozen console=False builds never crash.
    uv_config = uvicorn.Config(
        app_main.app,
        host=host,
        port=port,
        log_level="info",
        log_config=None,
        use_colors=False,
    )
    return uvicorn.Server(uv_config)


def _run_headless(host: str, port: int) -> int:
    config.setup_logging()
    config.ensure_user_dirs()
    vault_store.init_db()
    security.get_or_create_auth_token()

    if _is_port_in_use(host, port):
        print(f"[ERROR] Port {port} on {host} is already in use.", file=sys.stderr, flush=True)
        return 1

    server = _build_uvicorn_server(host, port)
    server.run()
    return 0


def _run_gui(host: str, port: int) -> int:
    import tkinter as tk
    from tkinter import messagebox

    config.setup_logging()
    config.ensure_user_dirs()
    vault_store.init_db()
    token = security.get_or_create_auth_token()
    port_busy = _is_port_in_use(host, port)

    server: uvicorn.Server | None = None
    server_thread: threading.Thread | None = None

    root = tk.Tk()
    root.title(f"{config.APP_NAME} Backend")
    root.geometry("420x250")
    root.resizable(False, False)

    url = f"http://{host}:{port}"

    header = tk.Label(
        root,
        text=f"{config.APP_NAME} v{config.APP_VERSION}",
        font=("Segoe UI", 13, "bold"),
    )
    header.pack(pady=(14, 4))

    status_var = tk.StringVar()
    if port_busy:
        status_var.set(f"Port {port} is already in use (backend may already be running).")
        status_fg = "#b91c1c"
    else:
        status_var.set(f"Running locally on {url}")
        status_fg = "#15803d"

    status_lbl = tk.Label(root, textvariable=status_var, fg=status_fg, font=("Segoe UI", 9, "bold"), wraplength=380)
    status_lbl.pack(pady=(2, 10))

    note_lbl = tk.Label(
        root,
        text="Copy your local X-Assistant-Token once and paste it into\nthe Chrome Extension Side Panel → Settings tab.",
        font=("Segoe UI", 9),
        justify="center",
    )
    note_lbl.pack(pady=(0, 10))

    feedback_var = tk.StringVar(value="")
    feedback_lbl = tk.Label(root, textvariable=feedback_var, fg="#2563eb", font=("Segoe UI", 8))

    def copy_token() -> None:
        root.clipboard_clear()
        root.clipboard_append(token)
        root.update()
        feedback_var.set("X-Assistant-Token copied to clipboard.")

    def open_docs() -> None:
        webbrowser.open(f"{url}/docs")

    def stop_and_close() -> None:
        if server is not None:
            server.should_exit = True
        if server_thread is not None and server_thread.is_alive():
            server_thread.join(timeout=3.0)
        root.destroy()

    btn_frame = tk.Frame(root)
    btn_frame.pack(pady=4)

    tk.Button(btn_frame, text="Copy X-Assistant-Token", command=copy_token, width=22).grid(row=0, column=0, padx=4, pady=4)
    tk.Button(btn_frame, text="Open Swagger /docs", command=open_docs, width=18).grid(row=0, column=1, padx=4, pady=4)

    tk.Button(root, text="Stop Backend & Exit", command=stop_and_close, width=22).pack(pady=(6, 4))
    feedback_lbl.pack()

    if not port_busy:
        server = _build_uvicorn_server(host, port)
        server_thread = threading.Thread(target=server.run, daemon=True)
        server_thread.start()
        # Brief pause to verify startup didn't fail immediately
        time.sleep(0.2)
    else:
        messagebox.showwarning(
            config.APP_NAME,
            f"Port {port} on {host} is already in use.\n\n"
            "If Browsing Assistant is already running, close it first or use the existing instance.",
        )

    root.protocol("WM_DELETE_WINDOW", stop_and_close)
    root.mainloop()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Browsing Assistant Packaged Backend Launcher")
    parser.add_argument("--headless", action="store_true", help="Run without tkinter GUI window.")
    parser.add_argument("--show-token", action="store_true", help="Print stored X-Assistant-Token and exit.")
    parser.add_argument("--port", type=int, default=config.PORT, help=f"Port (default: {config.PORT}).")
    args = parser.parse_args()

    if args.show_token:
        print(security.get_or_create_auth_token())
        return 0

    config.PORT = args.port
    if args.headless:
        return _run_headless(config.HOST, args.port)
    return _run_gui(config.HOST, args.port)


if __name__ == "__main__":
    raise SystemExit(main())
