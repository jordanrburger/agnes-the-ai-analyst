"""Hover is one token: `--ds-state-hover` (design-tokens.css, foundation scale).

A `:hover` rule that paints a fixed grey (`--ds-surface-dim`, `--ds-surface-sunken`,
`--border-light`, `--ds-border-light`) or a hand-mixed ink wash is how the UI
grew ~99 different hover colours. Shared stylesheets are clean; the page
templates below still carry some and convert as each page is touched or moves
to React. The counts only go DOWN: lower an entry when you migrate one, delete
it at zero, and never add a file.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

_OLD_HOVER_BG = re.compile(
    r"background(?:-color)?\s*:\s*(?:"
    r"var\(--ds-surface-dim(?:,[^)]*)?\)|var\(--ds-surface-sunken(?:,[^)]*)?\)"
    r"|var\(--border-light(?:,[^)]*)?\)|var\(--ds-border-light\)"
    r"|color-mix\(in srgb, var\(--ds-text-primary\) \d+%, transparent\))"
)
_RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")

# Page templates still on an old hover grey: path -> number of declarations.
BASELINE = {
    "app/web/templates/_admin_prompts_repo_styles.html": 2,
    "app/web/templates/admin_access.html": 27,
    "app/web/templates/admin_adoption.html": 1,
    "app/web/templates/admin_adoption_user.html": 1,
    "app/web/templates/admin_corporate_memory.html": 1,
    "app/web/templates/admin_hub.html": 1,
    "app/web/templates/admin_session_analysis.html": 1,
    "app/web/templates/admin_session_detail.html": 1,
    "app/web/templates/admin_sessions.html": 2,
    "app/web/templates/admin_studio.html": 1,
    "app/web/templates/admin_tables.html": 8,
    "app/web/templates/admin_usage.html": 2,
    "app/web/templates/admin_users.html": 2,
    "app/web/templates/agents.html": 6,
    "app/web/templates/artifact_detail.html": 2,
    "app/web/templates/install.html": 1,
    "app/web/templates/library.html": 6,
    "app/web/templates/macros/_detail.html": 2,
    "app/web/templates/me_activity.html": 2,
    "app/web/templates/memory_domain_detail.html": 1,
    "app/web/templates/profile.html": 1,
    "app/web/templates/semantic_layer_list.html": 1,
    "app/web/templates/skills.html": 2,
}


def _files() -> list[Path]:
    css = [p for p in (ROOT / "app/web/static").rglob("*.css") if "vendor" not in p.parts]
    return css + list((ROOT / "app/web/templates").rglob("*.html")) + list((ROOT / "web/src").rglob("*.css"))


def _old_hover_counts() -> dict[str, int]:
    counts: dict[str, int] = {}
    for path in _files():
        n = sum(
            len(_OLD_HOVER_BG.findall(m.group(2)))
            for m in _RULE.finditer(path.read_text(encoding="utf-8"))
            if ":hover" in m.group(1)
        )
        if n:
            counts[str(path.relative_to(ROOT))] = n
    return counts


def test_hover_uses_the_state_token() -> None:
    counts = _old_hover_counts()
    grown = {f: (n, BASELINE.get(f, 0)) for f, n in counts.items() if n > BASELINE.get(f, 0)}
    assert not grown, (
        f"a :hover paints a fixed grey or a hand-mixed wash; use var(--ds-state-hover) (file: (now, allowed)): {grown}"
    )


def test_hover_baseline_only_shrinks() -> None:
    counts = _old_hover_counts()
    stale = {f: (counts.get(f, 0), n) for f, n in BASELINE.items() if counts.get(f, 0) < n}
    assert not stale, f"migrated some hovers: lower these BASELINE entries (file: (now, listed)): {stale}"
