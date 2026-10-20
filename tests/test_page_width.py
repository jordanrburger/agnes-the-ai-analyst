"""Every page shares one width (D48): `--width-page`, set once, used by every shell cap."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "app" / "web" / "static"
STYLE = STATIC / "style-custom.css"
PATTERNS = ROOT / "web" / "src" / "patterns" / "patterns.css"

RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
SHELL_MODIFIERS = {
    ".container",
    ".container--narrow",
    ".container--wide",
    ".container--full",
    ".container--app-screen",
    ".container.container--app-screen",
}
SHELL_CLASS = re.compile(r"\.container(?![\w-])")
FULL_BLEED = ("chat-page-body",)


def _rules(path: Path) -> list[tuple[str, str]]:
    text = COMMENT.sub("", path.read_text())
    return [(sel.strip(), body) for sel, body in RULE.findall(text)]


def _merged(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for sel, body in _rules(path):
        out[sel] = out.get(sel, "") + body
    return out


def _global_css() -> list[Path]:
    return [p for p in STATIC.rglob("*.css") if "vendor" not in p.parts]


def test_every_shell_caps_at_the_page_width() -> None:
    style = _merged(STYLE)
    for sel in (".container", ".idx-head", ".idx-band-inner"):
        assert "var(--width-page)" in style[sel], sel
    assert "var(--width-page" in _merged(STATIC / "css" / "admin-nav.css")[".admin-main"]
    assert "var(--width-page" in _merged(PATTERNS)[".index-page-frame"]


def test_no_page_resizes_the_shell() -> None:
    offenders = []
    for path in _global_css():
        for sel, body in _rules(path):
            if not SHELL_CLASS.search(sel) or not re.search(r"(^|;|\s)(max-)?width\s*:", body):
                continue
            if any(name in sel for name in FULL_BLEED):
                continue
            if all(part.strip() in SHELL_MODIFIERS for part in sel.split(",")):
                continue
            offenders.append(f"{path.relative_to(ROOT)}: {sel}")
    assert offenders == [], "Use the page width (D48) instead of resizing .container:\n" + "\n".join(offenders)
