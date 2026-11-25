from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SOURCE_ROOTS = (REPO / "app", REPO / "web" / "src")
SOURCE_SUFFIXES = {".css", ".html", ".ts", ".tsx", ".js", ".py"}
OWN_SCOPE = (REPO / "app" / "web" / "static" / "artifacts",)


def _sources() -> list[Path]:
    files: list[Path] = []
    for root in SOURCE_ROOTS:
        for path in root.rglob("*"):
            if path.suffix not in SOURCE_SUFFIXES or not path.is_file() or {"node_modules", "spa"} & set(path.parts):
                continue
            if path.name.endswith((".stories.tsx", ".test.ts", ".test.tsx")):
                continue
            files.append(path)
    return files


def test_every_ds_token_in_use_is_defined() -> None:
    defined: set[str] = set()
    used: dict[str, set[str]] = {}
    for path in _sources():
        text = path.read_text(encoding="utf-8", errors="ignore")
        defined.update(re.findall(r"(--ds-[\w-]+)\s*:", text))
        defined.update(re.findall(r"""['"](--ds-[\w-]+)['"]\s*[,:\]]""", text))
        if path.is_relative_to(OWN_SCOPE[0]):
            continue
        for name in re.findall(r"var\(\s*(--ds-[\w-]+)", text):
            used.setdefault(name, set()).add(str(path.relative_to(REPO)))
    missing = {name: sorted(paths) for name, paths in used.items() if name not in defined and not name.endswith("-")}
    assert not missing, f"--ds-* tokens read but never defined: {missing}"


def _ratchet():
    import importlib.util

    spec = importlib.util.spec_from_file_location("colour_ratchet", REPO / "scripts" / "colour_ratchet.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_hard_coded_colours_only_go_down() -> None:
    import json

    ratchet = _ratchet()
    baseline = json.loads(ratchet.BASELINE.read_text())
    current = ratchet.counts()
    grew = {path: (baseline[path], n) for path, n in current.items() if path in baseline and n > baseline[path]}
    assert not grew, (
        f"hard-coded colours added (baseline, now): {grew}. Read a role token from color-roles.css instead."
    )
    added = {path: n for path, n in current.items() if path not in baseline}
    vanished = sum(n for path, n in baseline.items() if path not in current)
    assert sum(added.values()) <= vanished, (
        f"hard-coded colours in files the baseline doesn't know: {added}. Read a role token from color-roles.css "
        "instead (a renamed file keeps its count from the file it replaced)."
    )
    total, ceiling = sum(current.values()), sum(baseline.values())
    assert total <= ceiling, (
        f"{total} hard-coded colours, above the baseline of {ceiling}. Read a role token from color-roles.css "
        "instead; after removing some, lock the gain in with: python scripts/colour_ratchet.py --write"
    )


def test_every_page_that_loads_tokens_also_loads_roles() -> None:
    loaders = [
        path
        for root in (REPO / "app" / "web" / "templates", REPO / "web" / "src", REPO / "web" / ".storybook")
        for path in root.rglob("*")
        if path.suffix in {".html", ".ts", ".tsx"}
        and path.is_file()
        and not path.name.endswith((".test.ts", ".test.tsx"))
        and re.search(r"""(href=|import )[^\n]*design-tokens\.css""", path.read_text(encoding="utf-8", errors="ignore"))
    ]
    assert loaders
    missing = [
        str(path.relative_to(REPO))
        for path in loaders
        if not all(name in path.read_text(encoding="utf-8") for name in ("color-scales.css", "color-roles.css"))
    ]
    assert not missing, f"load color-scales.css and color-roles.css next to design-tokens.css in: {missing}"


def test_only_the_role_layer_reads_scale_steps() -> None:
    allowed = {REPO / "app" / "web" / "static" / "css" / "color-roles.css"}
    readers = sorted(
        str(path.relative_to(REPO))
        for path in _sources()
        if path not in allowed and re.search(r"var\(\s*--ds-scale-", path.read_text(encoding="utf-8", errors="ignore"))
    )
    assert not readers, f"read a role token, not a scale step: {readers}"


DUPLICATE_NAMES = re.compile(
    r"var\(\s*(--ds-warn-(?:bg|ink|line)|--ds-info-(?:bg|ink|line)|--info-bg|--bg|--background|--surface)\s*[,)]"
)
DUPLICATE_BASELINE = 247


def test_duplicate_colour_names_are_not_read_by_new_code() -> None:
    uses = sum(
        len(DUPLICATE_NAMES.findall(path.read_text(encoding="utf-8", errors="ignore")))
        for path in _sources()
        if path.suffix in {".css", ".ts", ".tsx", ".html"}
    )
    assert uses <= DUPLICATE_BASELINE, (
        f"{uses} reads of a duplicate colour name (warn/info/surface aliases); "
        f"use --ds-status-*, --ds-accent-* or --ds-surface/--ds-bg. Baseline {DUPLICATE_BASELINE}."
    )


def test_generated_scales_are_fresh() -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "generate_colour_scales", REPO / "scripts" / "generate_colour_scales.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    assert module.CSS_OUT.read_text() == module.css(module.palette()), (
        "regenerate with: python scripts/generate_colour_scales.py"
    )
