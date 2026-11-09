#!/usr/bin/env python3
"""List classes and ``--ds-*`` tokens the static stylesheets define but nothing uses.

Project: Agnes — self-hosted AI harness.
Module: scripts/css_unused.py
Deps:   stdlib only
Tested: run by scripts/verify_syncmap.py

Key responsibilities:
- Read every sheet under ``app/web/static`` that the SPA document, a page
  record or an island loads, collect the class names its selectors name and
  the ``--ds-*`` custom properties it defines.
- Scan every consumer that can put a class on the page or read a token
  (React sources, server-rendered HTML in Python and templates, static JS,
  page records, the user docs) and print each class or token no consumer
  names, as ``class <name>`` / ``token <name>`` lines.
- ``--check`` compares the result with ``tests/snapshots/css_unused.txt``:
  a new entry is a blocking finding (delete the rule, or the class lost its
  last consumer) and a snapshot entry that is no longer unused must be
  removed with ``--write``, so the list only shrinks.

Design constraints:
- A consumer names a class when the class appears as a whole token, or when
  a token ending in ``-`` or ``_`` (a runtime-built name such as
  ``f"badge-{kind}"`` or ``` `cc-btn--${kind}` ```) is a prefix of it, so a
  class built at runtime is never reported.
- Tests, stories and gates are not consumers: a selector in a test does not
  put the class on a page.
"""

from __future__ import annotations

import argparse
import re
from collections.abc import Iterable
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
STATIC = REPO_ROOT / "app" / "web" / "static"
SNAPSHOT_PATH = REPO_ROOT / "tests" / "snapshots" / "css_unused.txt"

CONSUMER_ROOTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("web/src", (".ts", ".tsx", ".html")),
    ("web/pages", (".json",)),
    ("web", (".html",)),
    ("app", (".py", ".html", ".md", ".json", ".txt")),
    ("app/web/static/js", (".js", ".mjs")),
    ("app/web/static/artifacts", (".js", ".mjs", ".html")),
    ("src", (".py", ".html")),
    ("services", (".py", ".html")),
    ("cli", (".py", ".html", ".md")),
    ("docs/operator/news-content-guide.md", (".md",)),
)
TOKEN_READER_ROOTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    *CONSUMER_ROOTS,
    ("app/web/static", (".css",)),
    ("web/src", (".css",)),
)
_NOT_CONSUMER = re.compile(
    r"(\.test\.|\.spec\.|\.stories\.|/__tests__/|/node_modules/|/web/gates/|/static/spa/|/app/brand_assets/)"
)
_PREFIX_MIN = 3

_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
_CLASS_IN_SELECTOR = re.compile(r"\.(-?[A-Za-z_][\w-]*)")
_FUNCTIONAL_PSEUDO = re.compile(r":(?:not|is|where|has|matches)\(")
_WORD = re.compile(r"-?-?[A-Za-z_][\w-]*")
_TOKEN_DEF = re.compile(r"(?<![\w-])(--ds-[\w-]+)\s*:")


def stylesheets() -> list[Path]:
    return sorted([STATIC / "style-custom.css", *(STATIC / "css").glob("*.css")])


def _strip_strings(text: str) -> str:
    return re.sub(r"\"[^\"\n]*\"|'[^'\n]*'", '""', text)


def selector_preludes(css: str) -> Iterable[str]:
    css = _COMMENT.sub("", css)
    depth_stack: list[bool] = []
    start = 0
    for i, ch in enumerate(css):
        if ch == "{":
            prelude = css[start:i].strip()
            is_rule = bool(prelude) and not prelude.startswith("@")
            in_decl = any(depth_stack) and depth_stack[-1]
            if is_rule and not in_decl:
                yield prelude
            depth_stack.append(is_rule)
            start = i + 1
        elif ch == "}":
            if depth_stack:
                depth_stack.pop()
            start = i + 1
        elif ch == ";":
            start = i + 1


def _top_level(selector: str) -> str:
    out: list[str] = []
    depth = 0
    i = 0
    while i < len(selector):
        match = _FUNCTIONAL_PSEUDO.match(selector, i)
        if depth == 0 and match:
            depth = 1
            i = match.end()
            continue
        ch = selector[i]
        if depth:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def classes_in_selector(selector: str, *, top_level_only: bool = False) -> set[str]:
    text = _strip_strings(re.sub(r"\[[^\]]*\]", "", selector))
    if top_level_only:
        text = _top_level(text)
    return set(_CLASS_IN_SELECTOR.findall(text))


def defined_classes(css: str) -> set[str]:
    return {cls for prelude in selector_preludes(css) for cls in classes_in_selector(prelude)}


def defined_tokens(css: str) -> set[str]:
    return set(_TOKEN_DEF.findall(_COMMENT.sub("", css)))


def _files(roots: tuple[tuple[str, tuple[str, ...]], ...], exclude: set[Path]) -> Iterable[Path]:
    seen: set[Path] = set()
    for root, suffixes in roots:
        base = REPO_ROOT / root
        if base.is_file():
            glob: Iterable[Path] = [base]
        elif not base.is_dir():
            continue
        else:
            glob = base.glob("*") if root == "web" else base.rglob("*")
        for path in glob:
            if path in seen or path in exclude or not path.is_file() or path.suffix not in suffixes:
                continue
            if _NOT_CONSUMER.search(path.as_posix()):
                continue
            seen.add(path)
            yield path


def _words(paths: Iterable[Path], *, strip_token_defs: bool = False) -> set[str]:
    words: set[str] = set()
    for path in paths:
        text = path.read_text(encoding="utf-8", errors="ignore")
        if path.suffix == ".css":
            text = _COMMENT.sub("", text)
            if strip_token_defs:
                text = _TOKEN_DEF.sub("", text)
        words.update(_WORD.findall(text))
    return words


def _prefixes(words: set[str]) -> tuple[str, ...]:
    return tuple(sorted(w for w in words if len(w) >= _PREFIX_MIN and w[-1] in "-_"))


def _named(name: str, words: set[str], prefixes: tuple[str, ...]) -> bool:
    return name in words or name.startswith(prefixes)


def unused_classes(sheets: list[Path]) -> list[str]:
    defined: set[str] = set()
    for sheet in sheets:
        defined |= defined_classes(sheet.read_text(encoding="utf-8"))
    words = _words(_files(CONSUMER_ROOTS, set(sheets)))
    prefixes = _prefixes(words)
    return sorted(cls for cls in defined if not _named(cls, words, prefixes))


def unused_tokens(sheets: list[Path]) -> list[str]:
    defined: set[str] = set()
    for sheet in sheets:
        defined |= defined_tokens(sheet.read_text(encoding="utf-8"))
    words = _words(_files(TOKEN_READER_ROOTS, set()), strip_token_defs=True)
    prefixes = tuple(p for p in _prefixes(words) if p.startswith("--ds-") and len(p) > len("--ds-"))
    return sorted(tok for tok in defined if not _named(tok, words, prefixes))


def census() -> list[str]:
    sheets = stylesheets()
    return [*(f"class {c}" for c in unused_classes(sheets)), *(f"token {t}" for t in unused_tokens(sheets))]


def read_snapshot() -> list[str]:
    if not SNAPSHOT_PATH.is_file():
        return []
    return [line for line in SNAPSHOT_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]


def compare(current: list[str], snapshot: list[str]) -> tuple[list[str], list[str]]:
    now, before = set(current), set(snapshot)
    return sorted(now - before), sorted(before - now)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help=f"Store the list in {SNAPSHOT_PATH.relative_to(REPO_ROOT)}.")
    mode.add_argument("--check", action="store_true", help="Fail when the list differs from the snapshot.")
    mode.add_argument("--count", action="store_true", help="Print only the class and token counts.")
    args = parser.parse_args(argv)

    current = census()
    if args.write:
        SNAPSHOT_PATH.write_text("".join(f"{line}\n" for line in current), encoding="utf-8")
        print(f"css-unused: wrote {len(current)} entries")
        return 0
    if args.count:
        classes = sum(1 for line in current if line.startswith("class "))
        print(f"classes {classes}\ntokens {len(current) - classes}")
        return 0
    if args.check:
        added, gone = compare(current, read_snapshot())
        for line in added:
            print(f"css-unused: new unused {line} — delete its rules, or keep a consumer for it")
        for line in gone:
            print(f"css-unused: {line} is no longer unused — run python3 scripts/css_unused.py --write")
        return 1 if added or gone else 0
    print("\n".join(current))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
