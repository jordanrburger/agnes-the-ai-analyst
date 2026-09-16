"""Entry point: python -m services.apps_runner

Logging is configured HERE, before uvicorn takes over, because uvicorn does
not configure the root logger: its default dictConfig attaches handlers to its
own `uvicorn*` loggers only. Without this the sidecar ran with a bare root
logger, so every `logging.getLogger(__name__)` line it emits below WARNING was
dropped on the floor and `docker logs agnes-apps-runner-1` showed the access
log and nothing else — the kai-sandbox gateway's create/pause/reap trail
(`services/apps_runner/kai_sandbox_gateway.py`) included, which is exactly the
trail an operator needs when a chat sandbox misbehaves.

This is the one place the sidecar reaches into `app.`: `setup_logging` is the
fleet's single logging entrypoint, so the sidecar's lines arrive in the same
JSON shape, at the same `LOG_LEVEL`, as every other Agnes process. The
request-serving modules (`api.py`, `sandbox_api.py`, `kai_sandbox_gateway.py`)
still import nothing from `src.`/`app.` — the isolation that matters is that
this process holds no database handle and no policy, not which formatter it
prints with.
"""

from __future__ import annotations

import logging

import uvicorn

from app.logging_config import setup_logging
from services.apps_runner.api import app

#: The internal compose network only — never published to the host.
HOST = "0.0.0.0"
PORT = 8600


def configure_logging() -> None:
    """Agnes's shared logging setup for this process, plus one deviation."""
    setup_logging(__name__)
    # `setup_logging` pins uvicorn's access log to WARNING. For the app that is
    # right — it has request-id-tagged logs and a metrics endpoint answering
    # the same question. This sidecar has neither, so its access log is the
    # only per-request trace an operator can read, and silencing it here would
    # take away the one thing `docker logs` used to show while adding the rest.
    # Follow the configured level instead.
    logging.getLogger("uvicorn.access").setLevel(logging.getLogger().level)


def main() -> None:
    configure_logging()
    # log_config=None: uvicorn would otherwise run its own dictConfig from
    # inside `run()` — i.e. AFTER configure_logging — and take its loggers
    # back off the root handler, undoing both the JSON formatting and the
    # level we just set.
    uvicorn.run(app, host=HOST, port=PORT, log_config=None)


if __name__ == "__main__":
    main()
