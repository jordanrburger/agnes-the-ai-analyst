import argparse
import html
import json
import os
import re
from pathlib import Path

import httpx

MCP_PATH = "/api/mcp/http"
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
BOOTSTRAP = re.compile(r'<script id="agnes-bootstrap" type="application/json">(.*?)</script>', re.DOTALL)


def rpc_messages(response: httpx.Response) -> list[dict]:
    if "text/event-stream" in response.headers.get("content-type", ""):
        return [
            json.loads(line[5:]) for line in response.text.splitlines() if line.startswith("data:") and line[5:].strip()
        ]
    return [response.json()] if response.text.strip() else []


def rpc_result(response: httpx.Response, method: str) -> dict:
    if response.status_code != 200:
        raise SystemExit(f"MCP {method}: HTTP {response.status_code}")
    messages = rpc_messages(response)
    error = next((m["error"] for m in messages if "error" in m), None)
    if error is not None:
        raise SystemExit(f"MCP {method}: JSON-RPC error {error.get('code')}")
    result = next((m["result"] for m in messages if "result" in m), None)
    if not isinstance(result, dict):
        raise SystemExit(f"MCP {method}: no result")
    return result


def mcp_tools(client: httpx.Client) -> list[dict]:
    headers = dict(MCP_HEADERS)
    init = {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "rcqa", "version": "1"}}
    response = client.post(
        MCP_PATH, json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": init}, headers=headers
    )
    rpc_result(response, "initialize")
    if response.headers.get("mcp-session-id"):
        headers["Mcp-Session-Id"] = response.headers["mcp-session-id"]
    client.post(MCP_PATH, json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers=headers)
    tools, cursor, request_id = [], None, 2
    while True:
        params = {"cursor": cursor} if cursor else {}
        response = client.post(
            MCP_PATH,
            json={"jsonrpc": "2.0", "id": request_id, "method": "tools/list", "params": params},
            headers=headers,
        )
        result = rpc_result(response, "tools/list")
        tools += [
            {"name": t["name"], "description": (t.get("description") or "")[:200]} for t in result.get("tools", [])
        ]
        cursor = result.get("nextCursor")
        request_id += 1
        if not cursor:
            return tools


def bootstrap_routes(base_url: str, session_token: str, page: str) -> list | None:
    cookies = httpx.Cookies()
    cookies.set("access_token", session_token, domain=httpx.URL(base_url).host)
    with httpx.Client(base_url=base_url, cookies=cookies, timeout=60, follow_redirects=False) as client:
        match = BOOTSTRAP.search(client.get(page).text)
    return json.loads(html.unescape(match.group(1))).get("routes", []) if match else None


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Fetch the live surface of an instance: /openapi.json, MCP tools/list (admin PAT) and, with "
        "--state, the SPA bootstrap routes list per persona. Reads AGNES_RC_URL and AGNES_RC_TOKEN."
    )
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--state", type=Path, help="state.json from mint_personas.py, for the bootstrap routes")
    parser.add_argument("--page", default="/me/activity", help="an SPA page that embeds the bootstrap")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    for stale in args.out.glob("routes.*.json"):
        stale.unlink()
    base_url = os.environ["AGNES_RC_URL"].rstrip("/")
    with httpx.Client(
        base_url=base_url, headers={"Authorization": f"Bearer {os.environ['AGNES_RC_TOKEN']}"}, timeout=60
    ) as admin:
        spec = admin.get("/openapi.json")
        spec.raise_for_status()
        (args.out / "openapi.json").write_text(spec.text)
        tools = mcp_tools(admin)
    (args.out / "mcp_tools.json").write_text(json.dumps(tools, indent=1))
    print("openapi paths:", len(spec.json().get("paths", {})), "| mcp tools:", len(tools))
    if args.state:
        state = json.loads(args.state.read_text())
        missing = []
        for key, persona in sorted(state["personas"].items()):
            target = args.out / f"routes.{key}.json"
            routes = bootstrap_routes(base_url, persona["session_token"], args.page)
            if routes is None:
                missing.append(key)
                continue
            target.write_text(json.dumps(routes, indent=1))
            print(f"{key}: {len(routes)} bootstrap routes")
        if missing:
            raise SystemExit(f"no bootstrap on {args.page} for: {', '.join(missing)}")


if __name__ == "__main__":
    main()
