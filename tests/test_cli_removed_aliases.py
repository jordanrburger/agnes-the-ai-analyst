"""The one-release CLI aliases are gone — and the one hidden synonym that was
never a deprecation stays.

`cli/deprecation.py` describes the policy: a renamed path lives one release as
a hidden alias that prints the new path, then goes. These are the aliases that
policy retired. An old spelling now fails the way any unknown command does, so
a script that still uses one breaks loudly instead of running through a shim
nobody remembers.

The semantic-layer aliases are pinned next to their canonical commands in
`tests/test_cli_semantic_consolidation.py`; `connectors`/`connector`/`artefacts`
in `tests/test_vocabulary_canon.py`. This module covers the rest and the
counter-example.
"""

from __future__ import annotations

import pytest
from typer.testing import CliRunner

from cli.main import app

runner = CliRunner()


@pytest.mark.parametrize(
    "argv",
    [
        ["admin", "usage"],
        ["admin", "usage", "export"],
        ["admin", "usage", "chat-cost"],
    ],
)
def test_admin_usage_is_gone_and_telemetry_is_the_name(argv):
    gone = runner.invoke(app, [*argv, "--help"])
    assert gone.exit_code == 2, gone.output
    assert "No such command" in gone.output

    current = runner.invoke(app, ["admin", "telemetry", *argv[2:], "--help"])
    assert current.exit_code == 0, current.output


def test_self_update_is_a_kept_synonym_not_a_deprecated_alias():
    """`agnes self-update` was asked for as a permanent verb (issue #617) and
    resolves to the same command as `self-upgrade`; it never printed a
    deprecation notice and is not on the sunset list. A sweep that removes
    every hidden alias must not take it along."""
    result = runner.invoke(app, ["self-update", "--help"])
    assert result.exit_code == 0, result.output
    assert "Deprecated" not in result.output
