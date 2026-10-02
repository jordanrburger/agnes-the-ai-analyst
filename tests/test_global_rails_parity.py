"""The Codex rails mirror the Claude rails and speak in tools, not commands."""

import pathlib
import re


def _steps(path):
    return re.findall(r"^\d+\. \*\*(.+?)\*\*", pathlib.Path(path).read_text(), re.MULTILINE)


def test_codex_rails_mirror_claude_rails_step_for_step():
    steps = _steps("cli/templates/global_rails.md")
    assert steps, "no numbered bold steps found in the Claude rails"
    assert steps == _steps("cli/templates/global_rails_codex.md")


def test_codex_rails_name_tools_not_commands():
    text = pathlib.Path("cli/templates/global_rails_codex.md").read_text()
    assert "`agnes " not in text.split("Full protocol")[0]
    for tool in (
        "catalog",
        "schema",
        "describe",
        "query",
        "snapshot_create",
        "metrics_list",
        "get_semantic_context",
        "server_info",
    ):
        assert f"`{tool}`" in text
