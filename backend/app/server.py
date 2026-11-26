"""Authoritative Uvicorn launch entrypoint with `--no-proxy-headers` enforced.

Run via `python -m app.server` so Uvicorn never independently rewrites `request.client.host`
and proxy trust is governed exclusively by `TRUSTED_PROXY_IPS` in `app.core.rate_limit.get_client_ip`.
"""

from __future__ import annotations

import os

import uvicorn

from app.core.config import get_settings


def main() -> None:
    # Fail closed on invalid configuration before binding any network port.
    settings = get_settings()
    host = os.environ.get("APP_HOST", "127.0.0.1")
    port = int(os.environ.get("APP_PORT", "8000"))
    workers = int(os.environ.get("APP_WORKERS", "1"))
    reload_enabled = (not settings.is_production) and os.environ.get("APP_RELOAD", "false").lower() == "true"

    uvicorn.run(
        "app.main:app",
        host=host,
        port=port,
        workers=1 if reload_enabled else max(1, workers),
        reload=reload_enabled,
        proxy_headers=False,
    )


if __name__ == "__main__":
    main()
