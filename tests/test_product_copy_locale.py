"""#2499: product copy is American English — guard the rendered surface.

"Artefacts" in the UI (reported twice, a week apart) and British forms
turning up in generated documents were both symptoms of the same gap: no
guard ever checked which locale shipped. This file is that guard for the
part of the surface it can check WITHOUT false positives — the web UI
(``app/web/templates`` + ``app/web/static/js`` and ``.../css``, vendor
excluded).

Scoped there deliberately, not to ``app/`` at large: a Python file mixes
docstrings and inline comments — legitimate developer prose nobody but a
contributor reads — with the much smaller set of strings that actually
reach a user (an HTTP error ``detail``, a CLI ``help=``, a FastAPI route
docstring feeding OpenAPI). Telling those apart needs per-callsite judgment
(a human did that once, fixing the batch this guard exists to protect), not
a naming pattern a script can key on — a scanner over all of ``app/`` would
false-positive on every design-rationale comment in the codebase's own
heavily-commented style and teach the next author to ignore this file. The
HTML/JS/CSS layer has no such split: comments are mechanically stripped
below (block and line forms, all three languages), and everything left over
IS what a user's browser renders — the same "renderable text" contract
``tests/test_vocabulary_contract.py`` and ``tests/test_product_vocabulary.py``
already use for word-choice, reused here for spelling.

The word list is deliberately narrow: unambiguous American/British pairs
that appear in this codebase's own conventions (``color``, ``organize``,
``behavior``, ``artifact`` — see ``config/claude_md_template.txt``'s
"Write American English" rule and ``app/chat/agent_profile.py``'s
``WRITING_LOCALE_RAILS``, the generated-content half of #2499's fix).
Ambiguous forms with legitimate American usage overlap (``grey``,
``cancelled``, ``dialogue``, ``programme``) are left out on purpose — a
guard that flags a defensible spelling teaches the next author to silence
it, which is how a real finding stops being read.

``artefact``/``artefacts`` is deliberately NOT in the word list: this
codebase already keeps it at the wire level on purpose (the ``/artefacts``
route, ``#nav-artefacts``, ``save-artefact`` — see
``tests/test_vocabulary_canon.py``, which polices exactly when "artefact" is
allowed to surface vs. retired to "collection"/"artifact"). A spelling guard
duplicating that word-choice guard's job would only fight it.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = REPO_ROOT / "app" / "web" / "templates"
STATIC = REPO_ROOT / "app" / "web" / "static"

#: Unambiguous British-only forms (verb/noun/adjective inflections included).
#: Every pattern is a word-boundary-anchored alternative; the compiled
#: pattern below ORs them together so one pass over a file's renderable text
#: finds every hit.
_BRITISH_FORMS = [
    r"colour(?:s|ed|ing)?",
    r"organis(?:e|es|ed|ing|ation|ations)",
    r"summaris(?:e|es|ed|ing)",
    r"analys(?:e|es|ed|ing)",
    r"behaviour(?:s|al)?",
    r"licence(?:s|d)?",
    r"catalogu(?:e|es|ed|ing)",
    r"customis(?:e|es|ed|ing|ation)",
    r"prioritis(?:e|es|ed|ing|ation)",
    r"optimis(?:e|es|ed|ing|ation)",
    r"initialis(?:e|es|ed|ing|ation|ations)",
    r"normalis(?:e|es|ed|ing|ation)",
    r"serialis(?:e|es|ed|ing|ation)",
    r"recognis(?:e|es|ed|ing|able)",
    r"categoris(?:e|es|ed|ing|ation)",
    r"synchronis(?:e|es|ed|ing|ation)",
    r"finalis(?:e|es|ed|ing|ation)",
    r"emphasis(?:e|es|ed|ing)",
    r"maximis(?:e|es|ed|ing|ation)",
    r"minimis(?:e|es|ed|ing|ation)",
    r"stabilis(?:e|es|ed|ing|ation)",
    r"standardis(?:e|es|ed|ing|ation)",
    r"visualis(?:e|es|ed|ing|ation)",
    r"capitalis(?:e|es|ed|ing|ation)",
    r"realis(?:e|es|ed|ing|ation)",
    r"favour(?:s|ed|ing)?",
    r"neighbour(?:s|ing)?",
    r"defence",
    r"offence",
]

_PATTERN = re.compile(r"\b(?:" + "|".join(_BRITISH_FORMS) + r")\b", re.IGNORECASE)

#: (relative path, matched word lowercased) pairs that are internal
#: identifiers, not rendered copy, and the comment-stripper below cannot
#: see that on its own. Empty is the goal; every entry here must name why.
#:
#: ``skills.html``'s ``key: 'behaviour'`` mirrors the slot id
#: ``app/api/entity_builder.py``'s ``_SLOTS["agent"]`` uses internally
#: (``key="behaviour"``, pinned by ``tests/test_builder_progress_mirror.py``)
#: — never displayed; the *label* shown to a user is the sibling
#: ``'how it works'`` string, already American.
_ALLOWED: set[tuple[str, str]] = {
    ("app/web/templates/skills.html", "behaviour"),
    ("app/web/static/js/global_search.js", "analyses"),
}


def _blank_comments(src: str, *, css_like: bool) -> str:
    """Renderable text only: Jinja/HTML/CSS/JS comments blanked, one newline
    kept per newline removed so a reported line number still points at the
    right place in the original file (the bug a naive ``.sub("", ...)``
    causes — see git history on this exact pattern in
    ``tests/test_vocabulary_contract.py``)."""

    def _blank(m: re.Match[str]) -> str:
        return "\n" * m.group(0).count("\n")

    src = re.sub(r"\{#.*?#\}", _blank, src, flags=re.DOTALL)
    src = re.sub(r"<!--.*?-->", _blank, src, flags=re.DOTALL)
    src = re.sub(r"/\*.*?\*/", _blank, src, flags=re.DOTALL)
    if not css_like:
        # Whole-line AND trailing `//` comments. `(?<!:)` guards a
        # protocol-relative or `https://` URL sitting in a string literal
        # earlier on the same line — the char right before a REAL comment's
        # `//` is never `:`.
        src = re.sub(r"(?m)(?<!:)//.*$", "", src)
    return src


def _renderable_files() -> list[Path]:
    files = sorted(TEMPLATES.rglob("*.html")) + sorted(TEMPLATES.rglob("*.jinja"))
    for sub in ("js", "css"):
        root = STATIC / sub
        if not root.exists():
            continue
        for path in sorted(root.rglob(f"*.{sub}")):
            if "vendor" in path.relative_to(STATIC).parts:
                continue
            files.append(path)
    return files


def test_web_ui_copy_is_american_english():
    """Every rendered string in the web UI uses American spelling.

    Catches exactly the class of bug #2499 reported: a British form ships in
    a template or a static script because nothing ever checked. Run against
    comment-stripped text — a design-rationale comment explaining a decision
    is not copy a user reads, and flagging it would teach the next author to
    ignore this file (the same reasoning `test_vocabulary_contract.py` and
    `test_product_vocabulary.py` already apply to word-choice)."""
    offenders = []
    for path in _renderable_files():
        rel = path.relative_to(REPO_ROOT).as_posix()
        css_like = path.suffix == ".css"
        text = _blank_comments(path.read_text(encoding="utf-8"), css_like=css_like)
        for lineno, line in enumerate(text.splitlines(), start=1):
            for m in _PATTERN.finditer(line):
                word = m.group(0).lower()
                if (rel, word) in _ALLOWED:
                    continue
                offenders.append(f"{rel}:{lineno}: {word!r} in {line.strip()[:100]!r}")
    assert not offenders, "British spelling in rendered web UI copy (see #2499):\n" + "\n".join(offenders)


def test_allowlist_entries_still_exist():
    """An allowlist entry that stops matching is dead weight the next
    finding could hide behind — same discipline `test_vocabulary_contract.py`
    holds its own (now-empty) `ALLOWED` set to."""
    for rel, word in _ALLOWED:
        path = REPO_ROOT / rel
        assert path.exists(), f"allowlisted path does not exist: {rel}"
        text = _blank_comments(path.read_text(encoding="utf-8"), css_like=path.suffix == ".css")
        found = any(m.group(0).lower() == word for m in _PATTERN.finditer(text))
        assert found, f"{rel} no longer contains {word!r} — drop the allowlist entry"
