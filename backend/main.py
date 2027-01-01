"""FastAPI entry point for Browsing Assistant local backend.

Run in Dev / College Viva Mode from inside d:\\browsing-assistant\\backend\\:
    uvicorn main:app --reload
"""

from __future__ import annotations

import argparse
import socket
import sys
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

import config
import security
import vault as vault_store
from routers import actions as actions_router
from routers import autofill as autofill_router
from routers import docs as docs_router
from routers import settings as settings_router
from routers import vault as vault_router


def _print_startup_banner(token: str) -> None:
    """Print local auth token to stdout terminal ONLY (never to log files)."""
    border = "=" * 64
    print(f"\n{border}")
    print(f"  {config.APP_NAME} v{config.APP_VERSION} ({config.RUN_MODE} mode)")
    print(f"  Server URL : http://{config.HOST}:{config.PORT}")
    print(f"  Swagger UI : http://{config.HOST}:{config.PORT}/docs")
    print(f"  Data Dir   : {config.USER_DATA_DIR}")
    print(f"  Auth Header: X-Assistant-Token")
    print(f"  Auth Token : {token}")
    print("  (Copy this token once into Extension Settings or /docs Authorize)")
    print(f"{border}\n", flush=True)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    logger = config.setup_logging()
    config.ensure_user_dirs()
    vault_store.init_db()
    token = security.get_or_create_auth_token()
    logger.info(
        "Backend started on http://%s:%d (%s mode).",
        config.HOST,
        config.PORT,
        config.RUN_MODE,
    )
    _print_startup_banner(token)
    yield
    logger.info("Backend shutting down.")


app = FastAPI(
    title="Browsing Assistant Local Backend",
    version=config.APP_VERSION,
    description=(
        "Local Python FastAPI companion for the Browsing Assistant Chrome MV3 extension. "
        "All protected /api/* routes require the X-Assistant-Token header."
    ),
    lifespan=lifespan,
)

# Tight CORS for extension origin(s) + exposed metadata headers.
cors_kwargs: dict = {
    "allow_credentials": False,
    "allow_methods": ["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    "allow_headers": ["Content-Type", "X-Assistant-Token"],
    "expose_headers": config.CORS_EXPOSE_HEADERS,
}
if config.CORS_ALLOW_ORIGINS:
    cors_kwargs["allow_origins"] = config.CORS_ALLOW_ORIGINS
else:
    cors_kwargs["allow_origin_regex"] = config.CORS_ALLOW_ORIGIN_REGEX

app.add_middleware(CORSMiddleware, **cors_kwargs)


# --- Public (Unauthenticated) Health Check ---
@app.get("/api/health", tags=["Health"])
def health_check() -> dict:
    """Lightweight status endpoint so the extension can detect if backend is running."""
    return {
        "status": "ok",
        "version": config.APP_VERSION,
        "mode": config.RUN_MODE,
        "auth_required": True,
    }


# --- Protected Feature Routers (Open Window for Future Feature C) ---
app.include_router(actions_router.router)
app.include_router(vault_router.router)
app.include_router(settings_router.router)
app.include_router(docs_router.router)
app.include_router(autofill_router.router)


def _is_port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((host, port)) == 0


def _cli() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(description="Browsing Assistant Backend")
    parser.add_argument(
        "--show-token",
        action="store_true",
        help="Print the stored X-Assistant-Token to this terminal and exit.",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=config.PORT,
        help=f"Port to bind on {config.HOST} (default: {config.PORT}).",
    )
    args = parser.parse_args()

    if args.show_token:
        print(security.get_or_create_auth_token())
        return

    if _is_port_in_use(config.HOST, args.port):
        print(
            f"[ERROR] Port {args.port} on {config.HOST} is already in use.\n"
            f"Close the existing Browsing Assistant process or run with --port <other_port>.",
            file=sys.stderr,
        )
        sys.exit(1)

    config.PORT = args.port
    try:
        uvicorn.run(app, host=config.HOST, port=args.port, log_level="info")
    except OSError as exc:
        print(
            f"[ERROR] Failed to start server on {config.HOST}:{args.port}: {exc}",
            file=sys.stderr,
        )
        sys.exit(1)


if __name__ == "__main__":
    _cli()
