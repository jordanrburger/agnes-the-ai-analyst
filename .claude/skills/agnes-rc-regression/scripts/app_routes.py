import argparse
import json
import os
import tempfile
from pathlib import Path

from fastapi.routing import APIRoute, APIWebSocketRoute
from starlette.routing import Mount, Route, WebSocketRoute

KEPT_ENVIRONMENT = {"PATH", "HOME", "LANG", "PYTHONPATH", "VIRTUAL_ENV", "TMPDIR", "SYSTEMROOT"}


def main() -> None:
    parser = argparse.ArgumentParser(
        description="List the routes /openapi.json does not show (include_in_schema=False and WebSocket routes) by "
        "building the app of the checkout on PYTHONPATH with DATA_DIR, STATE_DIR and CONFIG_DIR in a throwaway directory "
        "and the working directory, and an environment reduced to PATH, HOME, locale, PYTHONPATH, VIRTUAL_ENV and "
        "TMPDIR, so no operator config, flag or state is read or written. Run with "
        "PYTHONPATH=$RUN/src."
    )
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    args.out = args.out.resolve()
    with tempfile.TemporaryDirectory() as scratch:
        for name in list(os.environ):
            if name not in KEPT_ENVIRONMENT and not name.startswith("LC_"):
                del os.environ[name]
        for name in ("DATA_DIR", "STATE_DIR", "CONFIG_DIR"):
            os.environ[name] = str(Path(scratch) / name.lower())
            Path(os.environ[name]).mkdir()
        os.chdir(scratch)
        from app.main import create_app

        app = create_app()
    rows = []
    for route in app.routes:
        if isinstance(route, (APIWebSocketRoute, WebSocketRoute)):
            rows.append({"kind": "ws", "method": "WS", "path": route.path})
        elif isinstance(route, APIRoute) and not route.include_in_schema:
            rows += [{"kind": "hidden", "method": m, "path": route.path} for m in sorted(route.methods - {"HEAD"})]
        elif isinstance(route, Mount) and not route.path.startswith("/static"):
            rows.append({"kind": "mount", "method": "ANY", "path": route.path})
        elif isinstance(route, Route) and not isinstance(route, APIRoute):
            methods = sorted((route.methods or {"GET"}) - {"HEAD"})
            rows += [{"kind": "hidden", "method": m, "path": route.path} for m in methods]
    args.out.write_text(json.dumps(rows, indent=1))
    print(len(rows), "routes outside OpenAPI")


if __name__ == "__main__":
    main()
