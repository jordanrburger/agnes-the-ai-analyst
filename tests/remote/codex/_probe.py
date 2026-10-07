from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote

import pytest

from tests.remote._client import RemoteClient
from tests.remote._mcp import open_session
from tests.remote.codex._driver import CodexRun

MARKER = re.compile(r"AGNES-PROBE:([A-Za-z0-9\-_.!~*'()%]+):END")

_REPORT = """
const raw = typeof r === "string" ? r : JSON.stringify(r === undefined ? null : r);
const parse = (s) => { try { return JSON.parse(s); } catch (_) { return s; } };
let body = r;
if (typeof r === "string") {
  body = parse(r);
} else if (r && typeof r === "object" && r.structuredContent !== undefined && r.structuredContent !== null) {
  body = r.structuredContent;
} else if (r && typeof r === "object" && Array.isArray(r.content)) {
  body = parse(r.content.filter((c) => c && c.type === "text").map((c) => c.text).join(""));
}
if (body && typeof body === "object" && !Array.isArray(body) && Object.keys(body).length === 1 && "result" in body) {
  body = body.result;
}
const failed = thrown !== null || Boolean(r && typeof r === "object" && r.isError);
const haystack = raw + (thrown || "");
const out = {
  error: failed,
  message: failed ? haystack.slice(0, 2000) : null,
  found: Object.fromEntries(NEEDLES.map((n) => [n, haystack.includes(n)])),
  picked: Object.fromEntries(PICK.map((k) => [k, body && typeof body === "object" && k in body ? body[k] : null])),
  head: haystack.slice(0, HEAD),
};
text("AGNES-PROBE:" + encodeURIComponent(JSON.stringify(out)) + ":END");
"""


@dataclass(frozen=True)
class Probe:
    error: bool
    message: str | None
    found: dict[str, bool]
    picked: dict[str, Any]
    head: str

    def has(self, needle: str) -> bool:
        return bool(self.found.get(needle))


def mcp_probe(
    server: str,
    tool: str,
    arguments: dict,
    *,
    needles: tuple[str, ...] | list[str] = (),
    pick: tuple[str, ...] | list[str] = (),
    head: int = 600,
) -> dict:
    code = (
        f"const NEEDLES = {json.dumps(list(needles))};\n"
        f"const PICK = {json.dumps(list(pick))};\n"
        f"const HEAD = {int(head)};\n"
        "let r = null;\n"
        "let thrown = null;\n"
        f"try {{ r = await tools.mcp__{server}__{tool}({json.dumps(arguments)}); }} "
        "catch (e) { thrown = String((e && e.message) || e); }\n" + _REPORT
    )
    return {"type": "custom_tool_call", "name": "exec", "input": code}


def decode(output: str) -> Probe | None:
    match = MARKER.search(output)
    if not match:
        return None
    data = json.loads(unquote(match.group(1)))
    return Probe(
        error=bool(data.get("error")),
        message=data.get("message"),
        found=dict(data.get("found") or {}),
        picked=dict(data.get("picked") or {}),
        head=str(data.get("head") or ""),
    )


def probe_results(run: CodexRun, count: int) -> list[Probe]:
    assert run.returncode == 0, f"the scripted Codex turn did not complete: {json.dumps(run.events)[-1500:]}"
    decoded = [decode(output) for output in run.tool_outputs]
    missing = [i for i, p in enumerate(decoded) if p is None]
    assert len(decoded) == count and not missing, (
        f"expected {count} probe results, got {len(decoded)} (undecodable steps {missing}): "
        f"{[o[:300] for o in run.tool_outputs]}"
    )
    return [p for p in decoded if p is not None]


def first_cell(rows: Any) -> Any:
    if not isinstance(rows, list) or not rows:
        return None
    row = rows[0]
    if isinstance(row, dict):
        return next(iter(row.values()), None)
    if isinstance(row, list) and row:
        return row[0]
    return None


def hosted_tools(client: RemoteClient) -> set[str]:
    return set(open_session(client).tool_names())


def require_tools(offered: set[str], *names: str, who: str = "analyst_a") -> None:
    missing = [n for n in names if n not in offered]
    if missing:
        pytest.fail(f"the feature is on, but the hosted MCP server does not offer {', '.join(missing)} to {who}")
