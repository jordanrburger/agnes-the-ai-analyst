"""Every card has the same corner: `--ds-radius-card` (design-tokens.css, D21).

The token equals the corner the @keboola/design `Card` renders, so a card on a
classic page and one in React match by construction. Cards had drifted to ten
different corners (8, 9, 10, 12, 14, 16, 18px) written by hand. A rule whose
subject is a `.…card` class and sets `border-radius` must use the token; a modal
card uses the modal corner `--ds-radius-2xl`.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

_CARD = re.compile(r"\.[\w-]*card\b(?![\w-])")
_RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
_RADIUS = re.compile(r"border-radius\s*:\s*([^;]+);")
# Not cards, though the class name ends in "card".
_NOT_A_CARD = ("discard", "icon-slot--card")


def _files() -> list[Path]:
    css = [p for p in (ROOT / "app/web/static").rglob("*.css") if "vendor" not in p.parts]
    return css + list((ROOT / "app/web/templates").rglob("*.html")) + list((ROOT / "web/src").rglob("*.css"))


def _offenders() -> list[str]:
    found = []
    for path in _files():
        text = path.read_text(encoding="utf-8")
        for rule in _RULE.finditer(text):
            selector = " ".join(rule.group(1).split()).split("*/")[-1]
            subjects = [part.strip().split(" ")[-1] for part in selector.split(",")]
            if not any(_CARD.search(s) and "::" not in s for s in subjects):
                continue
            if any(word in selector for word in _NOT_A_CARD):
                continue
            radius = _RADIUS.search(rule.group(2))
            if not radius:
                continue
            value = radius.group(1).strip()
            modal = any("modal" in s or "dialog__card" in s for s in subjects)
            expected = "var(--ds-radius-2xl)" if modal else "var(--ds-radius-card)"
            if value in (expected, "0", "inherit") or "pill" in value or "50%" in value or "999" in value:
                continue
            line = text[: rule.start(2)].count("\n") + 1
            found.append(f"{path.relative_to(ROOT)}:{line} {subjects[-1]} → {value}")
    return found


def test_cards_use_the_card_corner() -> None:
    offenders = _offenders()
    assert not offenders, (
        "a card sets its own corner; use border-radius: var(--ds-radius-card) "
        "(a modal card: var(--ds-radius-2xl)):\n" + "\n".join(offenders)
    )
