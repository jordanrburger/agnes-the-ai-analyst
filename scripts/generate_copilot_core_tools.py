from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
from pathlib import Path


async def generated(root: Path) -> bytes:
    from mcp.server.mcpserver import MCPServer

    from app.api.mcp.foundation_tools import register_foundation_tools
    from app.chat.copilot_lazy_tools import CORE_TOOLS

    server = MCPServer("core-schema-export")
    register_foundation_tools(server, base_url="http://127.0.0.1:1", headers_fn=dict)
    tools = {
        tool.name: tool.model_dump(by_alias=True, exclude_none=True)
        for tool in await server.list_tools()
        if tool.name in CORE_TOOLS
    }
    if set(tools) != CORE_TOOLS:
        raise RuntimeError("Core foundation registry is incomplete")
    source = root / "app/api/mcp/foundation_tools.py"
    return (
        json.dumps(
            {"source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(), "tools": tools}, sort_keys=True, indent=2
        )
        + "\n"
    ).encode()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    sys.path.insert(0, str(args.root.resolve()))
    raw = asyncio.run(generated(args.root))
    if args.check:
        if args.output.read_bytes() != raw:
            raise SystemExit("Core schemas differ from the foundation registry")
    else:
        args.output.write_bytes(raw)


if __name__ == "__main__":
    main()
