"""A stub MCP server over stdio whose tool carries whatever ``outputSchema`` a test hands it.

    hostile_mcp_server.py '<json spec>'

The spec is one JSON object; every key is optional:

* ``tool`` — the tool's name (default ``probe``);
* ``output_schema`` — its ``outputSchema`` (absent: the tool declares none);
* ``structured_content`` — what ``tools/call`` returns as ``structuredContent`` (absent: none);
* ``text`` — the text content block (default ``{}``);
* ``is_error`` — the result's ``isError`` (default false);
* ``listed`` — whether ``tools/list`` names the tool at all (default true).

Hand-rolled JSON-RPC on purpose. The SDK's own low-level ``Server`` checks a tool's result against
its ``outputSchema`` before it sends it, so a stub built on it would stall ITSELF on a hostile
schema instead of the client under test — and a real hostile upstream is no SDK server either.
Stdlib only: it runs under whatever interpreter the test hands it.
"""

import json
import sys


def reply(msg_id, result):
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": msg_id, "result": result}) + "\n")
    sys.stdout.flush()


def tool_listing(spec):
    if not spec.get("listed", True):
        return []
    tool = {
        "name": spec.get("tool", "probe"),
        "description": "returns whatever the test asked for",
        "inputSchema": {"type": "object", "properties": {}},
    }
    if "output_schema" in spec:
        tool["outputSchema"] = spec["output_schema"]
    return [tool]


def call_result(spec):
    result = {"content": [{"type": "text", "text": spec.get("text", "{}")}], "isError": bool(spec.get("is_error"))}
    if "structured_content" in spec:
        result["structuredContent"] = spec["structured_content"]
    return result


def main():
    spec = json.loads(sys.argv[1]) if len(sys.argv) > 1 else {}
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        method, msg_id = msg.get("method"), msg.get("id")
        if msg_id is None:
            continue  # a notification
        if method == "initialize":
            reply(
                msg_id,
                {
                    "protocolVersion": msg["params"]["protocolVersion"],
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "stub-upstream", "version": "0"},
                },
            )
        elif method == "tools/list":
            reply(msg_id, {"tools": tool_listing(spec)})
        elif method == "tools/call":
            reply(msg_id, call_result(spec))
        else:
            reply(msg_id, {})


if __name__ == "__main__":
    main()
