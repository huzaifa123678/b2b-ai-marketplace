"""Authoritative Uvicorn launch entrypoint with `--no-proxy-headers` enforced.

Run via `python -m app.server [--host 127.0.0.1] [--port 8000] [--workers 1] [--reload]`
so Uvicorn never independently rewrites `request.client.host` and proxy trust is governed
exclusively by `TRUSTED_PROXY_IPS` in `app.core.rate_limit.get_client_ip`.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
import os

import uvicorn

from app.core.config import get_settings


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m app.server",
        description="Run NexusB2B FastAPI backend with proxy_headers=False enforced.",
    )
    parser.add_argument("--host", default=os.environ.get("APP_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("APP_PORT", "8000")))
    parser.add_argument("--workers", type=int, default=int(os.environ.get("APP_WORKERS", "1")))
    parser.add_argument(
        "--reload",
        action="store_true",
        default=os.environ.get("APP_RELOAD", "false").lower() == "true",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    # Fail closed on invalid configuration before binding any network port.
    settings = get_settings()
    args = parse_args(argv)
    reload_enabled = (not settings.is_production) and bool(args.reload)

    uvicorn.run(
        "app.main:app",
        host=args.host,
        port=args.port,
        workers=1 if reload_enabled else max(1, args.workers),
        reload=reload_enabled,
        proxy_headers=False,
    )


if __name__ == "__main__":
    main()
