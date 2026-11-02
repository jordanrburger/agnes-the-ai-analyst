#!/usr/bin/env python3
from __future__ import annotations

import argparse
import re
import sys
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Sequence
from pathlib import Path

EXIT_CLEAN = 0
EXIT_HIT = 1
EXIT_UNREADABLE = 2

_B64URL = r"[A-Za-z0-9_-]"

PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("jwt", re.compile(rf"(?P<secret>eyJ{_B64URL}{{8,}}\.eyJ{_B64URL}{{8,}}\.{_B64URL}*)")),
    ("github-token", re.compile(r"(?P<secret>\b(?:github_pat_[A-Za-z0-9_]{40,}|gh[pousr]_[A-Za-z0-9]{30,}))")),
    ("sk-key", re.compile(r"(?P<secret>(?<![A-Za-z0-9_-])sk-[A-Za-z0-9_-]{20,})")),
    ("agnes-setup-token", re.compile(rf"(?P<secret>(?<![A-Za-z0-9_-])st_{_B64URL}{{40,}})")),
    ("bearer", re.compile(r"(?i)\bbearer\s+(?P<secret>[A-Za-z0-9._~+/=-]{20,})")),
    (
        "authorization-header",
        re.compile(
            r"(?i)\bauthorization[\"']?\s*[:=]\s*[\"']?(?:(?:bearer|basic|token|digest)\s+)?"
            r"(?P<secret>[A-Za-z0-9._~+/=-]{8,})"
        ),
    ),
    (
        "credential-assignment",
        re.compile(
            r"(?i)(?:token|ticket|password|passwd|secret|api[_-]?key)"
            r"(?:\s*=\s*[\"']?|[\"']\s*:\s*[\"'])(?P<secret>[^\s\"'&,;<>]{12,})"
        ),
    ),
    (
        "jws-like",
        re.compile(
            r"(?P<secret>(?<![A-Za-z0-9_.-])"
            r"(?=[A-Za-z0-9_-]*[A-Z])(?=[A-Za-z0-9_-]*[a-z])(?=[A-Za-z0-9_-]*[0-9])[A-Za-z0-9_-]{20,}\."
            r"(?=[A-Za-z0-9_-]*[A-Z])(?=[A-Za-z0-9_-]*[a-z])(?=[A-Za-z0-9_-]*[0-9])[A-Za-z0-9_-]{20,}\."
            r"[A-Za-z0-9_-]{20,}(?![A-Za-z0-9_.-]))"
        ),
    ),
)

PATTERN_NAMES: tuple[str, ...] = tuple(name for name, _ in PATTERNS)


def compile_allow(expressions: Iterable[str] | None) -> list[re.Pattern[str]]:
    return [re.compile(expr) for expr in expressions or ()]


def _allowed(value: str, allow: Sequence[re.Pattern[str]]) -> bool:
    return any(pattern.search(value) for pattern in allow)


def _spans(text: str, allow: Sequence[re.Pattern[str]]) -> list[tuple[int, int, str]]:
    found: list[tuple[int, int, str]] = []
    for name, pattern in PATTERNS:
        for match in pattern.finditer(text):
            start, end = match.span("secret")
            if _allowed(match.group("secret"), allow):
                continue
            if any(start < kept_end and kept_start < end for kept_start, kept_end, _ in found):
                continue
            found.append((start, end, name))
    return found


def find_secrets(text: str, allow: Sequence[re.Pattern[str]] = ()) -> list[str]:
    names: list[str] = []
    for _, _, name in sorted(_spans(text, allow)):
        if name not in names:
            names.append(name)
    return names


def scan_text(text: str, allow: Sequence[re.Pattern[str]] = ()) -> list[tuple[int, str]]:
    hits: list[tuple[int, str]] = []
    for number, line in enumerate(text.splitlines(), start=1):
        hits.extend((number, name) for name in find_secrets(line, allow))
    return hits


def redact(text: str, allow: Sequence[re.Pattern[str]] = ()) -> str:
    result = text
    for name, pattern in PATTERNS:
        pieces: list[str] = []
        cursor = 0
        for match in pattern.finditer(result):
            if _allowed(match.group("secret"), allow):
                continue
            start, end = match.span("secret")
            pieces.append(result[cursor:start])
            pieces.append(f"[redacted: {name}]")
            cursor = end
        pieces.append(result[cursor:])
        result = "".join(pieces)
    return result


def scan_file(path: Path, allow: Sequence[re.Pattern[str]] = ()) -> list[tuple[int, str]]:
    return scan_text(path.read_text(encoding="utf-8", errors="replace"), allow)


XML_ENCODING = re.compile(rb"^\s*<\?xml[^>]*encoding=[\"']([A-Za-z0-9._-]+)[\"']")


def _redact_tree(root: ET.Element, allow: Sequence[re.Pattern[str]]) -> tuple[bool, list[str]]:
    changed = False
    names: list[str] = []

    def clean(value: str | None) -> str | None:
        nonlocal changed
        if not value:
            return value
        found = find_secrets(value, allow)
        if not found:
            return value
        changed = True
        names.extend(found)
        return redact(value, allow)

    for element in root.iter():
        element.text = clean(element.text)
        element.tail = clean(element.tail)
        for key in list(element.attrib):
            element.attrib[key] = clean(element.attrib[key]) or ""
    return changed, names


def _redact_xml(data: bytes, allow: Sequence[re.Pattern[str]]) -> tuple[bytes, list[str]] | None:
    declared = XML_ENCODING.match(data)
    encoding = declared.group(1).decode("ascii") if declared else "utf-8"
    try:
        builder = ET.TreeBuilder(insert_comments=True)
        parser = ET.XMLParser(target=builder)
        parser.feed(data)
        root = parser.close()
    except ET.ParseError:
        return None
    changed, names = _redact_tree(root, allow)
    if not changed:
        return data, []
    rendered = ET.tostring(root, encoding=encoding, xml_declaration=True)
    return rendered, names


def redact_file_in_place(path: Path, allow: Sequence[re.Pattern[str]] = ()) -> tuple[int, list[tuple[int, str]]]:
    data = path.read_bytes()
    raw_hits = scan_text(data.decode("utf-8", errors="replace"), allow)
    reported = list(raw_hits)
    result: bytes | None = None
    if data.lstrip().startswith(b"<"):
        outcome = _redact_xml(data, allow)
        if outcome is not None:
            result, names = outcome
            seen = {name for _, name in raw_hits}
            reported.extend((0, name) for name in dict.fromkeys(names) if name not in seen)
    if result is None:
        text = data.decode("utf-8", errors="surrogateescape")
        result = redact(text, allow).encode("utf-8", errors="surrogateescape")
    if result != data:
        path.write_bytes(result)
    remaining = scan_text(result.decode("utf-8", errors="replace"), allow)
    return (EXIT_HIT if remaining else EXIT_CLEAN), reported


def redact_in_place(files: Sequence[Path], allow: Sequence[re.Pattern[str]] = ()) -> int:
    status = EXIT_CLEAN
    unreadable = False
    for path in files:
        try:
            code, reported = redact_file_in_place(path, allow)
        except OSError as exc:
            print(f"{path}: unreadable ({type(exc).__name__})", file=sys.stderr)
            unreadable = True
            continue
        for number, name in reported:
            print(f"{path}:{number}: {name}")
        if code == EXIT_HIT:
            print(f"{path}: still holds a secret-like string after redaction", file=sys.stderr)
            status = EXIT_HIT
    return EXIT_UNREADABLE if unreadable else status


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Scan files for secret-like strings (JWTs including Agnes PATs, bearer tokens, credential "
            "assignments, Authorization headers, prefixed API keys). Prints only 'path:line: pattern', "
            "never the matched value. Exit 0 clean, 1 on a hit, 2 when a file is unreadable."
        )
    )
    parser.add_argument("files", nargs="+", type=Path, help="files to scan")
    parser.add_argument(
        "--allow",
        action="append",
        default=[],
        metavar="REGEX",
        help="ignore a match whose value matches this regex (repeatable), for known safe fixtures",
    )
    parser.add_argument(
        "--redact-in-place",
        action="store_true",
        help=(
            "rewrite each file with the matches replaced, then re-scan it; exit 0 when clean, 1 when a hit "
            "remains (the caller deletes the file), 2 when unreadable. XML (junit) is rewritten through the "
            "parser so attributes and CDATA are covered."
        ),
    )
    args = parser.parse_args(argv)
    try:
        allow = compile_allow(args.allow)
    except re.error as exc:
        print(f"scan_secrets: invalid --allow regex: {exc}", file=sys.stderr)
        return EXIT_UNREADABLE
    if args.redact_in_place:
        return redact_in_place(args.files, allow)
    status = EXIT_CLEAN
    unreadable = False
    for path in args.files:
        try:
            hits = scan_file(path, allow)
        except OSError as exc:
            print(f"{path}: unreadable ({type(exc).__name__})", file=sys.stderr)
            unreadable = True
            continue
        for number, name in hits:
            print(f"{path}:{number}: {name}")
        if hits:
            status = EXIT_HIT
    return EXIT_UNREADABLE if unreadable else status


if __name__ == "__main__":
    sys.exit(main())
