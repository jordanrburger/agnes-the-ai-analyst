import argparse
import json
import os
import tempfile
from pathlib import Path

from fastapi.routing import APIRoute, APIWebSocketRoute
from starlette.routing import Mount, Route, WebSocketRoute

MAX_WRAPPERS = 8
KEPT_ENVIRONMENT = {"PATH", "HOME", "LANG", "PYTHONPATH", "VIRTUAL_ENV", "TMPDIR", "SYSTEMROOT"}


def mounted_app(mount: Mount) -> object:
    app = mount.app
    for _ in range(MAX_WRAPPERS):
        if getattr(app, "routes", None):
            return app
        inner = getattr(app, "app", None) or getattr(app, "_app", None)
        if inner is None:
            return app
        app = inner
    return app


def walk(routes: list, prefix: str, top_level: bool, ancestry: frozenset[int] = frozenset()) -> list[dict]:
    rows: list[dict] = []
    for route in routes:
        path = prefix + route.path if hasattr(route, "path") else prefix
        if isinstance(route, (APIWebSocketRoute, WebSocketRoute)):
            rows.append({"kind": "ws", "method": "WS", "path": path})
        elif isinstance(route, APIRoute):
            if not top_level or not route.include_in_schema:
                rows += [{"kind": "hidden", "method": m, "path": path} for m in sorted(route.methods - {"HEAD"})]
        elif isinstance(route, Mount):
            if path.startswith("/static"):
                continue
            inner = mounted_app(route)
            children = list(getattr(inner, "routes", None) or [])
            if id(inner) in ancestry:
                raise SystemExit(f"mount cycle at {path}")
            if children:
                rows += walk(children, path, top_level=False, ancestry=ancestry | {id(inner)})
            else:
                rows.append({"kind": "mount", "method": "ANY", "path": path})
        elif isinstance(route, Route):
            methods = sorted((route.methods or {"GET"}) - {"HEAD"})
            rows += [{"kind": "hidden", "method": m, "path": path} for m in methods]
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(
        description="List the routes /openapi.json does not show (include_in_schema=False and WebSocket routes) by "
        "building the app of the checkout on PYTHONPATH with DATA_DIR, STATE_DIR and CONFIG_DIR in a throwaway directory "
        "and the working directory, and an environment reduced to PATH, HOME, locale, PYTHONPATH, VIRTUAL_ENV and "
        "TMPDIR, so no operator config, flag or state is read or written. Run with "
        "PYTHONPATH=$RUN/src."
    )
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument(
        "--mcp-out", type=Path, help="also write every registered MCP foundation tool name, listed or hidden, here"
    )
    args = parser.parse_args()
    args.out = args.out.resolve()
    mcp_out = args.mcp_out.resolve() if args.mcp_out else None
    with tempfile.TemporaryDirectory() as scratch:
        for name in list(os.environ):
            if name not in KEPT_ENVIRONMENT and not name.startswith("LC_"):
                del os.environ[name]
        for name in ("DATA_DIR", "STATE_DIR", "CONFIG_DIR"):
            os.environ[name] = str(Path(scratch) / name.lower())
            Path(os.environ[name]).mkdir()
        os.chdir(scratch)
        from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES, RETIRED_TOOL_NAMES
        from app.main import create_app

        app = create_app()
    rows = walk(app.routes, "", top_level=True, ancestry=frozenset({id(app)}))
    args.out.write_text(json.dumps(rows, indent=1))
    if mcp_out:
        mcp_out.write_text(json.dumps(sorted(set(FOUNDATION_TOOL_NAMES) | RETIRED_TOOL_NAMES), indent=1))
    print(len(rows), "routes outside OpenAPI")


if __name__ == "__main__":
    main()
