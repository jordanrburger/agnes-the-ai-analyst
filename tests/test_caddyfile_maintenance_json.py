from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
_MAIN = _ROOT / "Caddyfile"
_MTIER = _ROOT / "deploy" / "caddy" / "Caddyfile.mtier"
_FILES = [pytest.param(_MAIN, id="Caddyfile"), pytest.param(_MTIER, id="Caddyfile.mtier")]


def _handle_errors_blocks(text: str) -> list[str]:
    blocks = []
    for match in re.finditer(r"^\s*handle_errors 50[23][ 0-9]* \{", text, re.MULTILINE):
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


@pytest.mark.parametrize("path", _FILES)
def test_both_site_blocks_have_a_maintenance_handler(path):
    assert len(_handle_errors_blocks(path.read_text())) == 2


def test_main_caddyfile_does_not_mark_gateway_timeouts():
    for block in _handle_errors_blocks(_MAIN.read_text()):
        assert block.lstrip().startswith("handle_errors 502 503 {")


@pytest.mark.parametrize("path", _FILES)
def test_every_maintenance_handler_sets_retry_and_marker_headers(path):
    for block in _handle_errors_blocks(path.read_text()):
        assert re.search(r"^\s*header Retry-After 15$", block, re.MULTILINE)
        assert re.search(r"^\s*header X-Agnes-Maintenance upgrading$", block, re.MULTILINE)


@pytest.mark.parametrize("path", _FILES)
def test_browsers_still_get_the_html_page(path):
    for block in _handle_errors_blocks(path.read_text()):
        assert re.search(r"@maintenance_html header Accept \*text/html\*", block)
        html = block[block.index("handle @maintenance_html") : block.index("\n\t\thandle {")]
        assert ("rewrite * /maintenance.html" in html and "file_server" in html) or "body <<HTML" in html


@pytest.mark.parametrize("path", _FILES)
def test_machine_clients_get_a_json_503(path):
    for block in _handle_errors_blocks(path.read_text()):
        rest = block[block.index("\n\t\thandle {") :]
        assert "header Content-Type application/json" in rest
        match = re.search(r"respond `([^`]+)` 503", rest)
        assert match
        body = json.loads(match.group(1))
        assert body["error"] == "server_upgrading"
        assert body["retry_after"] == 15
        assert "<" not in body["detail"]
