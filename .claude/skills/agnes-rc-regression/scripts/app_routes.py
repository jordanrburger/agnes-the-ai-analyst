import argparse
import json
import os
import tempfile
from pathlib import Path

from fastapi.routing import APIRoute, APIWebSocketRoute
from starlette.routing import WebSocketRoute


def main() -> None:
    parser = argparse.ArgumentParser(
        description="List the routes /openapi.json does not show (include_in_schema=False and WebSocket routes) by "
        "building the app of the checkout on PYTHONPATH against a throwaway DATA_DIR. Run with PYTHONPATH=$RUN/src."
    )
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as data_dir:
        os.environ["DATA_DIR"] = data_dir
        from app.main import create_app

        app = create_app()
    rows = []
    for route in app.routes:
        if isinstance(route, (APIWebSocketRoute, WebSocketRoute)):
            rows.append({"kind": "ws", "method": "WS", "path": route.path})
        elif isinstance(route, APIRoute) and not route.include_in_schema:
            rows += [{"kind": "hidden", "method": m, "path": route.path} for m in sorted(route.methods - {"HEAD"})]
    args.out.write_text(json.dumps(rows, indent=1))
    print(len(rows), "routes outside OpenAPI")


if __name__ == "__main__":
    main()
