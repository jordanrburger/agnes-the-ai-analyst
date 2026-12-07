from __future__ import annotations

import argparse
import ast
import io
import json
import re
import token
import tokenize
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BASELINE = REPO / "tests" / "brand_copy_ratchet_baseline.json"
ROOTS = (
    REPO / "web" / "src",
    REPO / "app",
    REPO / "cli",
    REPO / "services",
    REPO / "src",
    REPO / "config" / "claude_md_template.txt",
    REPO / "docs" / "api-reference.md",
)
KEPT_NAME_ROOTS = (REPO / "cli",)
SUFFIXES = {".py", ".ts", ".tsx", ".js", ".html", ".jinja", ".md", ".txt", ".json"}
JSON_COPY_ROOT = REPO / "app" / "agnes_features"
SKIP_DIRS = {"tests", "__tests__", "testing", "node_modules", "vendor", "spa", "__pycache__", "fonts"}
GENERATED = {"routeTree.gen.ts", "schema.d.ts"}

NAME = "Agnes"
PRODUCT_NAME = re.compile(r"(?<!X-)(?<!window\.)\bAgnes\b(?!\.app\b|\.[a-z_]|-macOS\b| CLI\b| Cowork\b| Desktop\b)")
MARKUP_COMMENTS = re.compile(r"\{#.*?#\}|<!--.*?-->", re.DOTALL)
BLOCK_COMMENTS = re.compile(r"/\*.*?\*/", re.DOTALL)
PY_STRING_TOKENS = {token.STRING, getattr(token, "FSTRING_MIDDLE", token.STRING)}


def _skipped(path: Path) -> bool:
    if not path.is_file() or path.suffix not in SUFFIXES or path.name in GENERATED:
        return True
    if SKIP_DIRS.intersection(path.relative_to(REPO).parts):
        return True
    if any(path.is_relative_to(root) for root in KEPT_NAME_ROOTS):
        return True
    if path.suffix == ".md" and path.is_relative_to(REPO / "web" / "src"):
        return True
    if path.suffix == ".json" and not path.is_relative_to(JSON_COPY_ROOT):
        return True
    return path.name.startswith("test_") or path.name.endswith(
        (".test.ts", ".test.tsx", ".stories.tsx", ".min.js", "_test.py")
    )


def _module_docstring_lines(text: str) -> range:
    try:
        body = ast.parse(text).body
    except SyntaxError:
        return range(0)
    first = body[0] if body else None
    if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
        return range(first.lineno, (first.end_lineno or first.lineno) + 1)
    return range(0)


def _python_strings(text: str) -> str:
    skip = _module_docstring_lines(text)
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return text
    return "\n".join(tok.string for tok in tokens if tok.type in PY_STRING_TOKENS and tok.start[0] not in skip)


def _strip_script_comments(text: str) -> str:
    kept: list[str] = []
    quote = ""
    i = 0
    while i < len(text):
        char = text[i]
        if quote:
            kept.append(char)
            if char == "\\" and i + 1 < len(text):
                kept.append(text[i + 1])
                i += 2
                continue
            if char == quote:
                quote = ""
            i += 1
            continue
        if char == "\\":
            kept.append(text[i : i + 2])
            i += 2
            continue
        if char in "'\"`":
            quote = char
            kept.append(char)
            i += 1
            continue
        if text.startswith("//", i):
            end = text.find("\n", i)
            i = len(text) if end == -1 else end
            continue
        kept.append(char)
        i += 1
    return "".join(kept)


def visible_text(path: Path) -> str:
    text = path.read_text(encoding="utf-8", errors="ignore")
    if path.suffix == ".py":
        return _python_strings(text) if NAME in text else ""
    text = MARKUP_COMMENTS.sub("", text)
    if path.suffix in {".ts", ".tsx", ".js"}:
        text = BLOCK_COMMENTS.sub("", text)
        if NAME in text:
            text = _strip_script_comments(text)
    return text


def count(path: Path) -> int:
    return len(PRODUCT_NAME.findall(visible_text(path)))


def _files():
    for root in ROOTS:
        yield from [root] if root.is_file() else sorted(root.rglob("*"))


def counts() -> dict[str, int]:
    found: dict[str, int] = {}
    for path in _files():
        if _skipped(path):
            continue
        n = count(path)
        if n:
            found[str(path.relative_to(REPO))] = n
    return found


def lowered(current: dict[str, int]) -> dict[str, int]:
    baseline = json.loads(BASELINE.read_text())
    return {path: min(n, baseline[path]) for path, n in current.items() if path in baseline}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    current = counts()
    if args.write:
        BASELINE.write_text(json.dumps(lowered(current), indent=1, sort_keys=True) + "\n")
    print(sum(current.values()), "hardcoded product names in", len(current), "files")


if __name__ == "__main__":
    main()
