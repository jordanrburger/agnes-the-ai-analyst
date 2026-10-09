"""`agnes sample <table>` works as a thin alias for `agnes describe -n 5`.

Regression coverage for #254: CLAUDE.md referenced ``sample`` for months
but only ``describe`` was registered. AI analysts following the docs
literally would hit "Usage: agnes [OPTIONS] COMMAND ..." until they
guessed the right name.
"""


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
