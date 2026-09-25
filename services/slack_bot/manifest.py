"""Render the Slack app manifest for this instance.

``manifest.yaml`` beside this module is the canonical scope set. The admin
Server config page shows it ready to paste, with this instance's host filled
in, because the operator docs that carry the two transport variants are not
part of what ships on an instance.
"""

import re
from pathlib import Path

_MANIFEST = Path(__file__).with_name("manifest.yaml")
_HOST_PLACEHOLDER = "YOUR-AGNES-HOST"
# Under Socket Mode Slack delivers over the outbound WebSocket, so every
# webhook URL is dropped; a stale `request_url` is the classic foot-gun.
_WEBHOOK_URL_LINE = re.compile(r"^\s*(?:url|request_url):.*\n", re.MULTILINE)


def render_manifest(host: str, *, transport: str = "http") -> str:
    """Return the manifest for ``transport`` (``http`` or ``socket``)."""
    if transport not in ("http", "socket"):
        raise ValueError(f"unknown Slack transport: {transport!r}")
    lines = _MANIFEST.read_text().splitlines(keepends=True)
    text = "".join(line for line in lines if not line.lstrip().startswith("#"))
    if transport == "socket":
        text = _WEBHOOK_URL_LINE.sub("", text)
        text = text.replace("socket_mode_enabled: false", "socket_mode_enabled: true")
    return text.replace(_HOST_PLACEHOLDER, host)
