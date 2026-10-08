"""Run the shipped, DOM-free "which bars apply at time T" rule through node.

``status-bar.js`` exports ``AgnesStatusBarRules.classify`` on the global
object BEFORE it touches ``document`` (see the file's own comment), so node
can evaluate the whole file as-is with no DOM and no copy of the source.
Mirrors ``tests/_slide_model_js.py``.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

STATUS_BAR_JS = Path("app/web/static/artifacts/status-bar.js")


def classify(now_iso: str, expires_at_iso: str, warning_days: int) -> dict:
    """``AgnesStatusBarRules.classify(new Date(now_iso).getTime(), ...)``,
    JSON-decoded."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = (
        STATUS_BAR_JS.read_text(encoding="utf-8")
        + "\nconst R = globalThis.AgnesStatusBarRules;\n"
        + f"const now = new Date({json.dumps(now_iso)}).getTime();\n"
        + f"const result = R.classify(now, {json.dumps(expires_at_iso)}, {json.dumps(warning_days)});\n"
        + "console.log(JSON.stringify(result));"
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def badge_label(status: str, expiry: dict | None) -> str:
    """``AgnesStatusBarRules.badgeLabel(status, expiry)`` — the collapsed
    presentation badge's text for a status and a ``classify`` result."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = (
        STATUS_BAR_JS.read_text(encoding="utf-8")
        + "\nconst R = globalThis.AgnesStatusBarRules;\n"
        + f"console.log(JSON.stringify(R.badgeLabel({json.dumps(status)}, {json.dumps(expiry)})));"
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def format_expiry(expires_at_iso: str) -> str:
    """``AgnesStatusBarRules.formatExpiry(iso)`` in an ``en-GB`` locale — the
    text the status bar shows for an expiry instant."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = (
        STATUS_BAR_JS.read_text(encoding="utf-8")
        + "\nconst R = globalThis.AgnesStatusBarRules;\n"
        + f"console.log(JSON.stringify(R.formatExpiry({json.dumps(expires_at_iso)}, 'en-GB')));"
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)
