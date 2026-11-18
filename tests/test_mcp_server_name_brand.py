from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = str(Path(__file__).parent.parent)

SSE = "from app.api.mcp_http import mcp; print(mcp.name)"
STREAMABLE = (
    "from app.api.mcp_streamable import _make_streamable_app; "
    "print(_make_streamable_app().state.mcp_streamable_instance.name)"
)


def _server_name(code: str, brand: str | None) -> str:
    env = {k: v for k, v in os.environ.items() if k != "AGNES_INSTANCE_BRAND"}
    if brand is not None:
        env["AGNES_INSTANCE_BRAND"] = brand
    out = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120, check=True
    )
    return out.stdout.strip().splitlines()[-1]


def test_sse_server_is_named_after_the_brand():
    assert _server_name(SSE, "Cuesta IQ") == "Cuesta IQ"


def test_streamable_server_is_named_after_the_brand():
    assert _server_name(STREAMABLE, "Cuesta IQ") == "Cuesta IQ"


def test_server_name_defaults_to_agnes_without_a_brand():
    assert _server_name(SSE, None) == "Agnes"
    assert _server_name(STREAMABLE, None) == "Agnes"
