from __future__ import annotations

import uvicorn

from app.logging_config import setup_logging
from services.computers_runner.api import app

HOST = "0.0.0.0"
PORT = 8791


def main() -> None:
    setup_logging(__name__)
    uvicorn.run(app, host=HOST, port=PORT, log_config=None)


if __name__ == "__main__":
    main()
