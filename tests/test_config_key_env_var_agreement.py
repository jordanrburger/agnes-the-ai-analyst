"""A config resolver's YAML key and its env var must name the SAME knob.

Live finding on the 2026-09-22 graph vocabulary alignment (PR review): three
callsites were left reading the RETIRED yaml path with the CURRENT env var --

    feature_enabled("facts", "enabled", env_var="AGNES_GRAPH_ENABLED")

which resolves `False` for an operator who set `graph.enabled: true` in
`instance.yaml` and never exported the variable. The graph read path worked, so
the instance looked healthy, while `delete_claims_for_file` and the orphan
sweep silently skipped: a replaced document kept serving claims for text it no
longer contained.

Nothing caught it, because each half was individually plausible. This pins the
pair instead: the env var's tail must match the config key it is passed with,
under the rename map in `app.instance_config.LEGACY_CONFIG_KEYS`.
"""

from __future__ import annotations

import ast
import pathlib
import re

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
_ROOTS = ("src", "app", "cli", "connectors", "services")

#: Resolvers whose first positional args are a config path and which accept an
#: `env_var=` keyword.
_RESOLVERS = {"feature_enabled", "feature_enabled_with_legacy", "get_value", "get_value_with_legacy"}

#: `AGNES_<SECTION>_<KEY>` is the convention; a few predate it. Keyed on the
#: env var, valued with the config section it legitimately belongs to.
_ENV_VAR_EXEMPTIONS: dict[str, str] = {}


def _string_arg(node: ast.expr) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _iter_resolver_calls():
    for root in _ROOTS:
        for path in (REPO_ROOT / root).rglob("*.py"):
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"))
            except (SyntaxError, UnicodeDecodeError):
                continue
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                fn = node.func
                name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", None)
                if name not in _RESOLVERS:
                    continue
                env_var = next(
                    (_string_arg(kw.value) for kw in node.keywords if kw.arg == "env_var"), None
                )
                if not env_var:
                    continue
                keys = [k for k in (_string_arg(a) for a in node.args) if k]
                if keys:
                    yield path.relative_to(REPO_ROOT), node.lineno, keys, env_var


def test_env_var_and_config_key_name_the_same_knob():
    """`AGNES_GRAPH_ENABLED` next to `("facts", "enabled")` is the bug."""
    from app.instance_config import LEGACY_CONFIG_KEYS

    # a retired key and its replacement both "belong to" the current env var
    retired_to_current = {tuple(old): tuple(new) for new, old in LEGACY_CONFIG_KEYS.items()}

    offenders: list[str] = []
    for rel, lineno, keys, env_var in _iter_resolver_calls():
        if env_var in _ENV_VAR_EXEMPTIONS:
            continue
        current = retired_to_current.get(tuple(keys))
        if current is None:
            continue  # not a renamed knob; nothing to disagree about
        expected_tail = "_".join(part.upper() for part in current)
        if env_var.endswith(expected_tail):
            offenders.append(
                f"  {rel}:{lineno}: {env_var} is the env var for "
                f"{'.'.join(current)}, but the config path passed is "
                f"{'.'.join(keys)} (retired). An operator who set "
                f"{'.'.join(current)} in instance.yaml resolves the DEFAULT here."
            )

    assert not offenders, (
        "config key and env var name different knobs at:\n"
        + "\n".join(offenders)
        + "\n\nPass the CURRENT config path with the current env var, through "
        "`feature_enabled_with_legacy` / `get_value_with_legacy` so the "
        "retired spelling is still honoured."
    )


def test_the_guard_can_actually_see_the_shape_it_pins():
    """Meta: the AST walk finds real resolver calls, so a green run means
    'no offenders', never 'nothing was scanned'."""
    found = list(_iter_resolver_calls())
    assert len(found) > 20, f"expected many env_var-carrying resolver calls, found {len(found)}"
    assert any(env == "AGNES_GRAPH_ENABLED" for *_rest, env in found), (
        "the graph switch should be among the scanned callsites"
    )
