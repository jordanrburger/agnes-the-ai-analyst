from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from scripts.ci.selection_rules import matches_any

REPO = Path(__file__).resolve().parents[2]
REGISTRY = "scripts/ci/prompt_surfaces.json"
ANALYST_TEMPLATE = "config/claude_md_template.txt"
TEXT_SUFFIXES = (".md", ".txt", ".tmpl")
CHECK_FILES = (
    REGISTRY,
    "scripts/ci/prompt_checks.py",
    "src/prompt_render.py",
    "app/api/claude_md.py",
    "tests/test_instruction_surface_parity.py",
    ".github/workflows/prompt-checks.yml",
)
SANDBOX_AXIS = "is_sandbox"
EXTRA_VARIANTS = (
    {"data_source": {"type": "bigquery", "source_types": ["bigquery"]}},
    {"data_source": {"type": "databricks", "source_types": ["databricks"]}},
    {
        "semantic_layer": {
            "has_models": True,
            "models": [{"slug": "s", "name": "S", "description": "", "instructions": "Use net revenue."}],
            "cache_ttl_hours": 24,
        }
    },
    {"collections": {"entries": [], "total": 0}},
    {"metrics": {"count": 0, "categories": []}},
    {"metrics": {"count": 1, "categories": []}},
    {
        "collections": {
            "entries": [{"id": "c", "slug": "c", "name": "C", "description": "d", "source": None, "files": 1}],
            "total": 5,
        }
    },
    {"server": {"url": "https://example.com", "hostname": "example.com", "public_url": ""}},
    {"instance": {"name": "Example", "subtitle": "", "brand": "Example"}},
    {"has_cli": False, "data_overview": {"shipped": True}},
    {"has_cli": False, "data_overview": {"shipped": False}},
)


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout


def registry(repo: Path = REPO) -> dict:
    return json.loads((repo / REGISTRY).read_text(encoding="utf-8"))


def surface_globs(repo: Path = REPO) -> list[str]:
    return sorted({surface["path"] for surface in registry(repo)["surfaces"]})


def touched_surfaces(changed: list[str], repo: Path = REPO) -> list[str]:
    globs = surface_globs(repo)
    return sorted(path for path in changed if path in CHECK_FILES or matches_any(path, globs))


def text_sources(repo: Path = REPO) -> list[str]:
    globs = surface_globs(repo)
    tracked = [path for path in git(repo, "ls-files", "-z").split("\0") if path]
    return sorted(path for path in tracked if path.endswith(TEXT_SUFFIXES) and matches_any(path, globs))


def changed_paths(repo: Path, base: str, head: str) -> list[str]:
    out = git(repo, "diff", "-z", "--no-renames", "--name-only", f"{base}...{head}", "--")
    return [path for path in out.split("\0") if path]


def _flag_variants(context: dict) -> list[tuple[str, dict]]:
    variants: list[tuple[str, dict]] = []
    for key, value in context.items():
        if key == SANDBOX_AXIS:
            continue
        if isinstance(value, bool):
            variants.append((key, {key: not value}))
        elif isinstance(value, dict):
            for inner, inner_value in value.items():
                if isinstance(inner_value, bool):
                    variants.append((f"{key}.{inner}", {key: {**value, inner: not inner_value}}))
    return variants


def render_variants(base_context: dict) -> list[tuple[str, dict]]:
    variants: list[tuple[str, dict]] = [("stub", {})]
    for sandbox in (False, True):
        shared = {SANDBOX_AXIS: sandbox}
        if sandbox != base_context.get(SANDBOX_AXIS):
            variants.append((f"{SANDBOX_AXIS}={sandbox}", shared))
        for name, override in _flag_variants(base_context):
            variants.append((f"{SANDBOX_AXIS}={sandbox} {name}", {**shared, **override}))
        for index, override in enumerate(EXTRA_VARIANTS, start=1):
            variants.append((f"{SANDBOX_AXIS}={sandbox} extra#{index}", {**shared, **override}))
    return variants


def render_all(template_text: str) -> tuple[int, list[str]]:
    from app.api.claude_md import _VALIDATION_STUB_CONTEXT
    from src.prompt_render import make_prompt_env

    template = make_prompt_env().from_string(template_text)
    variants = render_variants(_VALIDATION_STUB_CONTEXT)
    failures: list[str] = []
    for name, override in variants:
        try:
            template.render(**{**_VALIDATION_STUB_CONTEXT, **override})
        except Exception as exc:
            failures.append(f"{name}: {type(exc).__name__}: {exc}")
    return len(variants), failures


def rendered_size(template_text: str) -> tuple[int, int]:
    from app.api.claude_md import _VALIDATION_STUB_CONTEXT
    from src.prompt_render import make_prompt_env

    text = make_prompt_env().from_string(template_text).render(**_VALIDATION_STUB_CONTEXT)
    return len(text.encode("utf-8")), text.count("\n") + 1


def _read_at(repo: Path, ref: str | None, path: str) -> str | None:
    if ref is None:
        file = repo / path
        return file.read_text(encoding="utf-8") if file.is_file() else None
    try:
        return git(repo, "show", f"{ref}:{path}")
    except subprocess.CalledProcessError:
        return None


def size_report(repo: Path, base: str | None) -> list[str]:
    head_text = _read_at(repo, None, ANALYST_TEMPLATE)
    if head_text is None:
        return [f"`{ANALYST_TEMPLATE}` is not in this checkout."]
    base_text = _read_at(repo, base, ANALYST_TEMPLATE) if base else None

    def row(label: str, before: int | None, after: int) -> str:
        if before is None:
            return f"| {label} | n/a | {after} | n/a |"
        return f"| {label} | {before} | {after} | {after - before:+d} |"

    head_bytes, head_lines = rendered_size(head_text)
    base_bytes, base_lines = rendered_size(base_text) if base_text is not None else (None, None)
    base_raw = len(base_text.encode("utf-8")) if base_text is not None else None
    return [
        "| | Base | Head | Change |",
        "|---|---:|---:|---:|",
        row("Template bytes", base_raw, len(head_text.encode("utf-8"))),
        row("Rendered bytes (validation stub)", base_bytes, head_bytes),
        row("Rendered lines (validation stub)", base_lines, head_lines),
    ]


def cmd_decide(args: argparse.Namespace) -> int:
    if args.draft:
        print("run=false")
        print("# reason: draft pull request; the checks run when it is marked ready for review")
        return 0
    if not (args.base and args.head):
        print("run=true")
        print("# reason: no diff range given")
        return 0
    touched = touched_surfaces(changed_paths(Path(args.repo), args.base, args.head), Path(args.repo))
    print(f"run={'true' if touched else 'false'}")
    if not touched:
        print("# reason: the diff touches no registered prompt surface")
    for path in touched:
        print(f"# surface: {path}")
    return 0


def cmd_render(args: argparse.Namespace) -> int:
    text = _read_at(Path(args.repo), None, ANALYST_TEMPLATE)
    if text is None:
        print(f"`{ANALYST_TEMPLATE}` is missing")
        return 1
    count, failures = render_all(text)
    print(f"### Analyst prompt renders\n\n{count} renders over the validation context, {len(failures)} failed.")
    for failure in failures:
        print(f"- {failure}")
    return 1 if failures else 0


def cmd_size(args: argparse.Namespace) -> int:
    print("### Analyst prompt size\n")
    try:
        print("\n".join(size_report(Path(args.repo), args.base)))
    except Exception as exc:
        print(f"Size could not be computed: {type(exc).__name__}: {exc}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Report-only checks for a change to a registered prompt surface.")
    parser.add_argument("--repo", default=str(REPO))
    sub = parser.add_subparsers(dest="command", required=True)
    decide = sub.add_parser("decide")
    decide.add_argument("--base")
    decide.add_argument("--head")
    decide.add_argument("--draft", action="store_true")
    decide.set_defaults(func=cmd_decide)
    sub.add_parser("render").set_defaults(func=cmd_render)
    size = sub.add_parser("size")
    size.add_argument("--base")
    size.set_defaults(func=cmd_size)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
