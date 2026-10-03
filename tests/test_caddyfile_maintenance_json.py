from __future__ import annotations

import json
import re
from pathlib import Path

_CADDYFILE = Path(__file__).resolve().parent.parent / "Caddyfile"


def _handle_errors_blocks(text: str) -> list[str]:
    blocks = []
    for match in re.finditer(r"^\s*handle_errors 502 503 \{", text, re.MULTILINE):
        depth = 1
        k = match.end()
        while depth:
            if text[k] == "{":
                depth += 1
            elif text[k] == "}":
                depth -= 1
            k += 1
        blocks.append(text[match.start() : k])
    return blocks


def test_both_site_blocks_have_a_maintenance_handler():
    assert len(_handle_errors_blocks(_CADDYFILE.read_text())) == 2


def test_every_maintenance_handler_sets_retry_and_marker_headers():
    for block in _handle_errors_blocks(_CADDYFILE.read_text()):
        assert re.search(r"^\s*header Retry-After 15$", block, re.MULTILINE)
        assert re.search(r"^\s*header X-Agnes-Maintenance upgrading$", block, re.MULTILINE)


def test_browsers_still_get_the_html_page():
    for block in _handle_errors_blocks(_CADDYFILE.read_text()):
        assert re.search(r"@maintenance_html header Accept \*text/html\*", block)
        html = block[block.index("handle @maintenance_html") :]
        assert "rewrite * /maintenance.html" in html
        assert "file_server" in html


def test_machine_clients_get_a_json_503():
    for block in _handle_errors_blocks(_CADDYFILE.read_text()):
        assert "header Content-Type application/json" in block
        match = re.search(r"respond `([^`]+)` 503", block)
        assert match
        body = json.loads(match.group(1))
        assert body["error"] == "server_upgrading"
        assert body["retry_after"] == 15
        assert "<" not in body["detail"]
