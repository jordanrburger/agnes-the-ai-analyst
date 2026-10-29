"""A tool the server said nothing about must not be called a write (#2155).

The MCP builder's Tools section badged every tool that had not declared
``readOnlyHint: true`` as **writes**, with a tooltip that admitted the
substitution out loud: *"This tool can change data on the server. Unmarked
tools count as writes."* Most public MCP servers publish no ``annotations`` at
all, so the common case was Agnes asserting a write the server never mentioned
— reproduced against a public server whose three tools are ``ask_question``,
``read_wiki_contents`` and ``read_wiki_structure``, all three badged as writes.

What is pinned here is the split between the DEFAULT and the LABEL. The
default was already right and stays untouched: an unmarked tool arrives off and
registers as ``mutating``, because the server saying nothing is not the server
saying it is safe. Only the sentence changes — three labels over the tri-state
annotation the builder already carries.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSS = ROOT / "app" / "web" / "static" / "css" / "builder.css"


def test_the_unmarked_badge_is_styled_neutrally():
    """Not the amber: an absence of information is not a warning, and borrowing
    the warn tint is how an unannotated tool came to look like a declared one."""
    css = CSS.read_text(encoding="utf-8")
    block = re.search(r"\.mcp-unmarked \{.*?\}", css, re.DOTALL)
    assert block, ".mcp-unmarked has no style — the badge renders unstyled"
    assert "--ds-accent-warn" not in block.group(0)
    assert "#" not in block.group(0), "raw hex — the design system is tokens only"
