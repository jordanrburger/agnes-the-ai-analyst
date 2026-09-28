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


def test_a_retired_env_var_warns_by_name_through_the_switch_resolver(monkeypatch, caplog):
    """The compatibility story promises a one-time warning naming the key to
    rename. The YAML fallback gets that from `get_value_with_legacy`; the
    switch resolver's ENV branch reads `os.environ` directly, so it has to
    warn for itself — otherwise an operator who exported ONLY the retired
    variable is never told before it stops being read (review finding).
    """
    import logging

    from app import instance_config
    from app.switches import SWITCHES, switch_value

    switch = next(s for s in SWITCHES if s.name == "graph_visibility_mode")
    monkeypatch.delenv(switch.env_var, raising=False)
    monkeypatch.setenv(instance_config.LEGACY_ENV_VARS[switch.env_var], "all_evidence")
    instance_config._LEGACY_WARNED.clear()

    with caplog.at_level(logging.WARNING, logger="app.instance_config"):
        value = switch_value(switch.name)

    assert value == "all_evidence", "the retired variable must still be honoured"
    warnings = [r.getMessage() for r in caplog.records if "retired" in r.getMessage()]
    assert warnings, "the retired env var supplied the value but nothing warned"
    assert instance_config.LEGACY_ENV_VARS[switch.env_var] in warnings[0]
    assert switch.env_var in warnings[0], "the warning must name what to rename it TO"
    instance_config._LEGACY_WARNED.clear()


def test_the_current_env_var_still_wins_and_warns_about_nothing(monkeypatch, caplog):
    import logging

    from app import instance_config
    from app.switches import SWITCHES, switch_value

    switch = next(s for s in SWITCHES if s.name == "graph_visibility_mode")
    monkeypatch.setenv(switch.env_var, "any_evidence")
    monkeypatch.setenv(instance_config.LEGACY_ENV_VARS[switch.env_var], "all_evidence")
    instance_config._LEGACY_WARNED.clear()

    with caplog.at_level(logging.WARNING, logger="app.instance_config"):
        value = switch_value(switch.name)

    assert value == "any_evidence"
    assert not [r for r in caplog.records if "retired" in r.getMessage()]
    instance_config._LEGACY_WARNED.clear()


class TestNotFoundHintsStayMirrored:
    """The two "no readable node/edge" hints must name the same things.

    `cli/query_hints.py::graph_not_found_hint` and
    `app/api/mcp/foundation_tools.py::_GRAPH_NOT_FOUND_HINT` are deliberate
    copies — `app/` never imports from `cli/`, the dependency runs the other
    way — and the comment beside them says "if the wording ever needs to
    change, change both". Nothing enforced that, and the rename duly changed
    neither: both kept pointing operators at a `facts` feature flag the
    registry no longer had (review finding).

    Byte-equality is the wrong assertion — the surfaces legitimately differ
    ("the `graph_search` tool" vs "`graph_search`", quoting style). What must
    not drift is what they NAME: the feature flag an operator is told to ask
    about, and the tool they are told to call.
    """

    @staticmethod
    def _hints() -> tuple[str, str]:
        from app.api.mcp.foundation_tools import _GRAPH_NOT_FOUND_HINT
        from cli.query_hints import graph_not_found_hint

        return graph_not_found_hint("n_probe", surface="mcp"), _GRAPH_NOT_FOUND_HINT

    def test_both_name_the_registered_feature_flag(self):
        from app.switches import SWITCHES

        registered = {s.name for s in SWITCHES}
        for label, hint in zip(("cli", "mcp"), self._hints()):
            named = {w.strip("`") for w in hint.split() if w.startswith("`") and w.endswith("`")}
            flags = named & {"graph", "facts"}
            assert flags, f"the {label} hint names no feature flag at all"
            assert flags <= registered, (
                f"the {label} not-found hint points at {sorted(flags - registered)}, which the "
                "switch registry does not have — an operator would go looking for a flag that "
                "cannot be set"
            )

    @staticmethod
    def _named(hint: str) -> set[str]:
        """Every backtick-quoted token — the tools and flags a hint names.

        Comparing these rather than the prose is what lets the surfaces keep
        their legitimate phrasing differences ("the `graph_search` tool" vs
        "`graph_search`") while still catching a hint that starts naming
        something the other does not.
        """
        import re

        return set(re.findall(r"`([^`]+)`", hint))

    def test_both_name_exactly_the_same_tools_and_flags(self):
        """Set EQUALITY, not token presence.

        The first cut of this test asserted each hint merely *contained*
        `graph_search` and `graph`, which passes even when the two give
        conflicting guidance — one hint could gain a second tool, or point at
        a different flag, and both would still contain the required tokens
        (review finding on this test itself). What the "change both" comment
        beside these copies actually promises is that they name the same
        things, so that is what is asserted.
        """
        cli_hint, mcp_hint = self._hints()
        cli_named, mcp_named = self._named(cli_hint), self._named(mcp_hint)
        assert cli_named == mcp_named, (
            "the two not-found hints name different things — "
            f"only in cli: {sorted(cli_named - mcp_named)}, "
            f"only in mcp: {sorted(mcp_named - cli_named)}. They are deliberate "
            "copies; change both or neither."
        )
        assert cli_named, "neither hint names a tool or flag at all — the guard would be vacuous"

    def test_both_point_at_the_real_search_tool(self):
        """Equality alone permits SHARED drift.

        The previous cut asserted only that the two hints name the same
        things, which passes if BOTH are changed to the same wrong tool
        (review finding — the complement of the one before it, where
        presence passed divergence). Agreement and correctness are separate
        properties and this pair needs both.

        Derived from the tool registry rather than written as a literal: the
        hint's job is to tell a caller how to find a valid id, so it must
        name the graph family's search tool, whatever that tool is called.
        A literal here is what let an earlier guard on this PR certify the
        staleness it sat next to.
        """
        from app.api.mcp.foundation_tools import GRAPH_TOOL_NAMES

        search_tools = {n for n in GRAPH_TOOL_NAMES if n.endswith("_search")}
        assert len(search_tools) == 1, (
            f"expected exactly one search tool in the graph family, found {sorted(search_tools)} — "
            "this guard derives the expected name from the registry and needs it to be unambiguous"
        )
        search_tool = search_tools.pop()

        for label, hint in zip(("cli", "mcp"), self._hints()):
            named = self._named(hint)
            assert search_tool in named, (
                f"the {label} not-found hint no longer names {search_tool!r}, the tool that "
                f"answers the question it is asked ('how do I find a valid id?'); it names "
                f"{sorted(named)}"
            )
            stray_tools = {n for n in named if "_" in n} - set(GRAPH_TOOL_NAMES)
            assert not stray_tools, (
                f"the {label} hint names {sorted(stray_tools)}, which is not a registered graph "
                "tool — a caller following it would call something that does not exist"
            )

    def test_both_describe_the_same_subject_vocabulary(self):
        cli_hint, mcp_hint = self._hints()
        assert "node/edge" in cli_hint and "node/edge" in mcp_hint
