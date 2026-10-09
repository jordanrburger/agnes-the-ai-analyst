"""`agnes sample <table>` works as a thin alias for `agnes describe -n 5`.

Regression coverage for #254: CLAUDE.md referenced ``sample`` for months
but only ``describe`` was registered. AI analysts following the docs
literally would hit "Usage: agnes [OPTIONS] COMMAND ..." until they
guessed the right name.
"""

from unittest.mock import patch

import pytest


def test_sample_command_is_registered_in_typer():
    """`sample` shows up in `agnes --help`."""
    from cli.main import app
    from tests._cli import CliRunner

    runner = CliRunner()
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0, result.output
    assert "sample" in result.output, (
        f"`sample` not in `agnes --help` output: {result.output}"
    )


@pytest.mark.parametrize(
    "argv, n, as_json",
    [
        pytest.param(["sample", "orders"], 5, False, id="to_describe_with_default_n"),
        pytest.param(["sample", "orders", "-n", "20"], 20, False, id="n_override"),
        pytest.param(["sample", "orders", "--rows", "7"], 7, False, id="rows_long_flag"),
        pytest.param(["sample", "orders", "--json"], 5, True, id="json_flag"),
    ],
)
def test_sample_forwards(argv, n, as_json):
    from cli.main import app
    from tests._cli import CliRunner

    with patch("cli.commands.sample._describe") as mock_describe:
        result = CliRunner().invoke(app, argv)
    assert result.exit_code == 0, result.output
    mock_describe.assert_called_once_with(table_id="orders", n=n, json=as_json)
