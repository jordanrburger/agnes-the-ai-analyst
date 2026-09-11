"""#2438: ``agnes admin connection add`` covers every source type.

It used to be hardcoded to the Keboola shape — ``--stack-url`` and ``--token``
were REQUIRED and the config sent was always ``{"stack_url": ...}`` — so
``--source-type snowflake`` could only ever be refused by the server with
``400 snowflake connection requires config.account``. Five source types have
specs and the command could express one, against this repo's own REST × CLI
parity row (CONTRIBUTING.md's sync map).

The chosen shape is a generic ``--config '<json>'`` (plus ``--config-file``),
which needs no per-type CLI churn as connectors land, with the
discoverability paid back by pre-validating locally against the SERVER's own
spec and printing the whole shape on a miss (``agnes admin connection
specs``). Keboola's ``--stack-url`` shorthand still works unchanged.

``--token`` does NOT: it was removed, because a secret on argv is readable by
every process on the host, and ``TestTheCredentialNeverTravelsOnArgv`` below
asserts that removal. The credential comes from ``--token-env NAME`` or
``--token-file PATH`` — only the name or the path reaches argv — or from
``agnes admin connection secret <id>``'s hidden prompt afterwards. Do not
reintroduce a value-carrying flag.
"""

from __future__ import annotations

import json
import re
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from cli.main import app

runner = CliRunner()


@pytest.fixture(autouse=True)
def tmp_config(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "config").mkdir()
    yield tmp_path


_ANSI = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")


def _plain(output: str) -> str:
    """``--help`` output with the styling taken out.

    Typer renders help through rich, which styles each fragment of an option
    name separately: `--token-env` arrives as
    `ESC[1;36m-ESC[0mESC[1;36m-tokenESC[0mESC[1;36m-envESC[0m`, so a literal
    substring check finds nothing. It passed locally (no colour when the
    runner has no tty) and failed on CI, where colour is on — assert on the
    text, not on the terminal's rendering of it.
    """
    return _ANSI.sub("", output)


def _resp(status_code=200, json_data=None, text=""):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_data if json_data is not None else {}
    r.text = text
    return r


_SF_CONFIG = {
    "account": "xy12345",
    "user": "svc_agnes",
    "database": "ANALYTICS",
    "warehouse": "WH_S",
    "auth_type": "key_pair",
}


class TestGenericConfig:
    def test_creates_a_snowflake_connection(self):
        with patch(
            "cli.commands.admin_connection.api_post",
            return_value=_resp(201, {"id": "CONN1"}),
        ) as post:
            result = runner.invoke(
                app,
                [
                    "admin",
                    "connection",
                    "add",
                    "--name",
                    "sf-prod",
                    "--source-type",
                    "snowflake",
                    "--config",
                    json.dumps(_SF_CONFIG),
                ],
            )
        assert result.exit_code == 0, result.output
        payload = post.call_args.kwargs["json"]
        assert payload["source_type"] == "snowflake"
        assert payload["config"]["account"] == "xy12345"
        assert payload["config"]["auth_type"] == "key_pair"
        assert "CONN1" in result.output

    def test_posts_the_normalized_config_not_the_raw_json(self):
        """The local pre-validation runs the server's own validator, which
        normalizes — a trailing slash stripped here is a difference the
        server would otherwise have to make."""
        with patch(
            "cli.commands.admin_connection.api_post",
            return_value=_resp(201, {"id": "C"}),
        ) as post:
            result = runner.invoke(
                app,
                [
                    "admin",
                    "connection",
                    "add",
                    "--name",
                    "kbc",
                    "--config",
                    json.dumps({"stack_url": "https://connection.example.com/"}),
                ],
            )
        assert result.exit_code == 0, result.output
        assert post.call_args.kwargs["json"]["config"]["stack_url"] == "https://connection.example.com"

    def test_config_file(self, tmp_path):
        path = tmp_path / "sf.json"
        path.write_text(json.dumps(_SF_CONFIG))
        with patch(
            "cli.commands.admin_connection.api_post",
            return_value=_resp(201, {"id": "C"}),
        ) as post:
            result = runner.invoke(
                app,
                [
                    "admin",
                    "connection",
                    "add",
                    "--name",
                    "sf",
                    "--source-type",
                    "snowflake",
                    "--config-file",
                    str(path),
                ],
            )
        assert result.exit_code == 0, result.output
        assert post.call_args.kwargs["json"]["config"]["warehouse"] == "WH_S"

    def test_config_and_config_file_together_refused(self, tmp_path):
        path = tmp_path / "sf.json"
        path.write_text("{}")
        result = runner.invoke(
            app,
            [
                "admin",
                "connection",
                "add",
                "--name",
                "sf",
                "--source-type",
                "snowflake",
                "--config",
                "{}",
                "--config-file",
                str(path),
            ],
        )
        assert result.exit_code == 1
        assert "not both" in result.output

    def test_invalid_json_is_named_as_such(self):
        result = runner.invoke(
            app,
            [
                "admin",
                "connection",
                "add",
                "--name",
                "sf",
                "--source-type",
                "snowflake",
                "--config",
                "{not json}",
            ],
        )
        assert result.exit_code == 1
        assert "not valid JSON" in result.output

    def test_a_json_array_is_refused(self):
        result = runner.invoke(
            app,
            [
                "admin",
                "connection",
                "add",
                "--name",
                "sf",
                "--source-type",
                "snowflake",
                "--config",
                "[]",
            ],
        )
        assert result.exit_code == 1
        assert "JSON object" in result.output


class TestLocalPreValidation:
    def test_a_missing_required_key_never_reaches_the_server(self):
        """The point of validating locally: no round-trip, and the error can
        print the whole shape instead of the server's one sentence."""
        incomplete = {k: v for k, v in _SF_CONFIG.items() if k != "warehouse"}
        with patch("cli.commands.admin_connection.api_post") as post:
            result = runner.invoke(
                app,
                [
                    "admin",
                    "connection",
                    "add",
                    "--name",
                    "sf",
                    "--source-type",
                    "snowflake",
                    "--config",
                    json.dumps(incomplete),
                ],
            )
        assert result.exit_code == 1
        post.assert_not_called()
        assert "requires config.warehouse" in result.output
        # …and the whole shape, which is what a bare 400 could not give.
        assert "account" in result.output
        assert "auth_type" in result.output

    def test_no_config_at_all_prints_what_the_type_needs(self):
        with patch("cli.commands.admin_connection.api_post") as post:
            result = runner.invoke(
                app,
                ["admin", "connection", "add", "--name", "sf", "--source-type", "snowflake"],
            )
        assert result.exit_code == 1
        post.assert_not_called()
        assert "--config" in result.output
        assert "warehouse" in result.output

    def test_an_unknown_source_type_lists_the_known_ones(self):
        with patch("cli.commands.admin_connection.api_post") as post:
            result = runner.invoke(
                app,
                [
                    "admin",
                    "connection",
                    "add",
                    "--name",
                    "x",
                    "--source-type",
                    "oracle",
                    "--config",
                    "{}",
                ],
            )
        assert result.exit_code == 1
        post.assert_not_called()
        assert "unknown source_type" in result.output
        assert "snowflake" in result.output


class TestTheCredentialNeverTravelsOnArgv:
    """Security playbook §7: "Passwords for a CLI: read from env or
    `typer.prompt(hide_input=True)`, never a `typer.Option`."

    `add --token <value>` violated that outright — the value lands in
    `/proc/<pid>/cmdline`, `ps`, the shell history and CI logs (Devin Review
    on the PR, CWE-214). It is removed, and only the NAME of an env var or
    the PATH of a file goes on argv now.
    """

    def test_token_is_refused_with_the_replacements_named(self):
        with patch("cli.commands.admin_connection.api_post") as post:
            result = runner.invoke(
                app,
                [
                    "admin",
                    "connection",
                    "add",
                    "--name",
                    "kbc",
                    "--stack-url",
                    "https://connection.example.com",
                    "--token",
                    "tok",
                ],
            )
        assert result.exit_code == 1
        # Refused before anything is created, and it says what to do instead
        # — an unknown-option error would not.
        post.assert_not_called()
        assert "--token is removed" in result.output
        assert "--token-env" in result.output
        assert "--token-file" in result.output
        assert "agnes admin connection secret" in result.output

    def test_token_env_reads_the_variable(self, monkeypatch):
        monkeypatch.setenv("KBC_TOKEN", "tok-from-env")
        with (
            patch("cli.commands.admin_connection.api_post", return_value=_resp(201, {"id": "CONN1"})) as post,
            patch("cli.commands.admin_connection.api_put", return_value=_resp(204)) as put,
        ):
            result = runner.invoke(
                app,
                [
                    "admin",
                    "connection",
                    "add",
                    "--name",
                    "kbc-prod",
                    "--stack-url",
                    "https://connection.example.com",
                    "--token-env",
                    "KBC_TOKEN",
                ],
            )
        assert result.exit_code == 0, result.output
        assert post.call_args.kwargs["json"] == {
            "name": "kbc-prod",
            "source_type": "keboola",
            "config": {"stack_url": "https://connection.example.com"},
            "is_default": False,
        }
        put.assert_called_once_with(
            "/api/admin/source-connections/CONN1/secret",
            json={"value": "tok-from-env"},
        )

    def test_token_file_reads_the_file(self, tmp_path):
        f = tmp_path / "tok.txt"
        f.write_text("tok-from-file\n")
        with (
            patch("cli.commands.admin_connection.api_post", return_value=_resp(201, {"id": "C"})),
            patch("cli.commands.admin_connection.api_put", return_value=_resp(204)) as put,
        ):
            result = runner.invoke(
                app,
                [
                    "admin",
                    "connection",
                    "add",
                    "--name",
                    "kbc",
                    "--stack-url",
                    "https://connection.example.com",
                    "--token-file",
                    str(f),
                ],
            )
        assert result.exit_code == 0, result.output
        assert put.call_args.kwargs["json"] == {"value": "tok-from-file"}

    def test_an_unset_variable_fails_before_creating_anything(self, monkeypatch):
        monkeypatch.delenv("NOPE_UNSET", raising=False)
        with patch("cli.commands.admin_connection.api_post") as post:
            result = runner.invoke(
                app,
                [
                    "admin",
                    "connection",
                    "add",
                    "--name",
                    "kbc",
                    "--stack-url",
                    "https://connection.example.com",
                    "--token-env",
                    "NOPE_UNSET",
                ],
            )
        assert result.exit_code == 1
        post.assert_not_called()
        assert "NOPE_UNSET" in result.output

    def test_an_empty_file_fails_before_creating_anything(self, tmp_path):
        f = tmp_path / "empty.txt"
        f.write_text("  \n")
        with patch("cli.commands.admin_connection.api_post") as post:
            result = runner.invoke(
                app,
                [
                    "admin",
                    "connection",
                    "add",
                    "--name",
                    "kbc",
                    "--stack-url",
                    "https://connection.example.com",
                    "--token-file",
                    str(f),
                ],
            )
        assert result.exit_code == 1
        post.assert_not_called()

    def test_both_credential_flags_together_refused(self, tmp_path, monkeypatch):
        monkeypatch.setenv("KBC_TOKEN", "x")
        f = tmp_path / "tok.txt"
        f.write_text("y")
        result = runner.invoke(
            app,
            [
                "admin",
                "connection",
                "add",
                "--name",
                "kbc",
                "--stack-url",
                "https://connection.example.com",
                "--token-file",
                str(f),
                "--token-env",
                "KBC_TOKEN",
            ],
        )
        assert result.exit_code == 1
        assert "not both" in result.output

    def test_the_flag_carries_no_secret_in_help(self):
        """`--token` stays declared so the error above can fire, but hidden
        so `--help` does not advertise a removed, unsafe flag."""
        result = runner.invoke(app, ["admin", "connection", "add", "--help"])
        assert result.exit_code == 0, result.output
        help_text = _plain(result.output)
        assert "--token-env" in help_text
        assert "--token-file" in help_text
        # No assertion that the bare `--token` is absent: it is `hidden=True`
        # so it is not in the options table, but the command's own help prose
        # explains that it was removed and what to use instead — which is the
        # point. Asserting its absence from the whole rendered help would
        # forbid that sentence, and asserting its absence from just the
        # options table means parsing rich's box drawing.


class TestKeboolaShorthandStillWorks:
    def test_stack_url_builds_the_config(self):
        with patch(
            "cli.commands.admin_connection.api_post",
            return_value=_resp(201, {"id": "CONN1"}),
        ) as post:
            result = runner.invoke(
                app,
                [
                    "admin",
                    "connection",
                    "add",
                    "--name",
                    "kbc-prod",
                    "--stack-url",
                    "https://connection.example.com",
                ],
            )
        assert result.exit_code == 0, result.output
        assert post.call_args.kwargs["json"] == {
            "name": "kbc-prod",
            "source_type": "keboola",
            "config": {"stack_url": "https://connection.example.com"},
            "is_default": False,
        }

    def test_default_flag(self):
        with patch("cli.commands.admin_connection.api_post", return_value=_resp(201, {"id": "C"})) as post:
            result = runner.invoke(
                app,
                [
                    "admin",
                    "connection",
                    "add",
                    "--name",
                    "kbc",
                    "--stack-url",
                    "https://connection.example.com",
                    "--default",
                ],
            )
        assert result.exit_code == 0, result.output
        assert post.call_args.kwargs["json"]["is_default"] is True

    def test_stack_url_with_config_is_refused(self):
        result = runner.invoke(
            app,
            [
                "admin",
                "connection",
                "add",
                "--name",
                "kbc",
                "--stack-url",
                "https://connection.example.com",
                "--config",
                json.dumps({"stack_url": "https://other.example.com"}),
            ],
        )
        assert result.exit_code == 1
        assert "shorthand" in result.output


class TestTokenIsOptional:
    def test_without_a_token_the_connection_is_created_and_flagged_incomplete(self):
        """``--token`` was required, which forced a secret onto argv for what
        is really a second step. Omitting it must still create the row — and
        say the connection cannot reach anything yet, rather than reporting
        plain success."""
        with (
            patch("cli.commands.admin_connection.api_post", return_value=_resp(201, {"id": "C"})),
            patch("cli.commands.admin_connection.api_put") as put,
        ):
            result = runner.invoke(
                app,
                [
                    "admin",
                    "connection",
                    "add",
                    "--name",
                    "sf",
                    "--source-type",
                    "snowflake",
                    "--config",
                    json.dumps(_SF_CONFIG),
                ],
            )
        assert result.exit_code == 0, result.output
        put.assert_not_called()
        assert "No credential stored yet" in result.output
        assert "agnes admin connection secret" in result.output

    def test_the_snowflake_hint_names_the_passphrase_kind(self):
        """Key-pair setup has two secrets; the follow-up line has to mention
        the second one or an encrypted key silently fails to decrypt."""
        with patch("cli.commands.admin_connection.api_post", return_value=_resp(201, {"id": "C"})):
            result = runner.invoke(
                app,
                [
                    "admin",
                    "connection",
                    "add",
                    "--name",
                    "sf",
                    "--source-type",
                    "snowflake",
                    "--config",
                    json.dumps(_SF_CONFIG),
                ],
            )
        assert result.exit_code == 0, result.output
        assert "--kind passphrase" in result.output


class TestATypeWithNoCredentialOfItsOwn:
    """``--token`` must not write a slot the source never reads.

    A BigQuery connection authenticates instance-wide — ADC, then the
    ``BIGQUERY_SERVICE_ACCOUNT_JSON`` datasource secret — and nothing under
    ``connectors/bigquery/`` ever reads a connection's vault slot. The admin
    API does not type-restrict ``kind="storage"``, so the write is accepted,
    the connection badges as having a credential, and it authenticates
    nothing: a false success (Devin Review on the PR). The spec declares
    this (``uses_connection_secret``), so a new connector says so once
    instead of every client re-deriving it.
    """

    def test_a_credential_is_refused_for_bigquery(self, monkeypatch):
        monkeypatch.setenv("BQ_SA", "sa-json")
        with (
            patch("cli.commands.admin_connection.api_post") as post,
            patch("cli.commands.admin_connection.api_put") as put,
        ):
            result = runner.invoke(
                app,
                [
                    "admin",
                    "connection",
                    "add",
                    "--name",
                    "bq",
                    "--source-type",
                    "bigquery",
                    "--config",
                    json.dumps({"project": "my-project"}),
                    "--token-env",
                    "BQ_SA",
                ],
            )
        assert result.exit_code == 1
        # Refused BEFORE creating the row — a connection created and then
        # refused would leave the operator to clean up after a failure.
        post.assert_not_called()
        put.assert_not_called()
        assert "no credential of its own" in result.output
        assert "BIGQUERY_SERVICE_ACCOUNT_JSON" in result.output

    def test_without_a_token_it_says_the_credential_is_instance_wide(self):
        """ "No credential stored yet" would be the wrong sentence — there is
        nothing to store on this connection, ever."""
        with patch("cli.commands.admin_connection.api_post", return_value=_resp(201, {"id": "C"})):
            result = runner.invoke(
                app,
                [
                    "admin",
                    "connection",
                    "add",
                    "--name",
                    "bq",
                    "--source-type",
                    "bigquery",
                    "--config",
                    json.dumps({"project": "my-project"}),
                ],
            )
        assert result.exit_code == 0, result.output
        assert "No credential stored yet" not in result.output
        assert "carries no credential of its own" in result.output
        assert "BIGQUERY_SERVICE_ACCOUNT_JSON" in result.output

    def test_a_type_that_does_use_its_slot_is_unaffected(self, monkeypatch):
        monkeypatch.setenv("SF_KEY", "pem")
        with (
            patch("cli.commands.admin_connection.api_post", return_value=_resp(201, {"id": "C"})),
            patch("cli.commands.admin_connection.api_put", return_value=_resp(204)) as put,
        ):
            result = runner.invoke(
                app,
                [
                    "admin",
                    "connection",
                    "add",
                    "--name",
                    "sf",
                    "--source-type",
                    "snowflake",
                    "--config",
                    json.dumps(_SF_CONFIG),
                    "--token-env",
                    "SF_KEY",
                ],
            )
        assert result.exit_code == 0, result.output
        put.assert_called_once()


class TestCredentialNormalization:
    """The `storage` slot holds a Keboola token, a Databricks PAT, a
    SharePoint PEM — and a Snowflake PASSWORD, whose leading or trailing
    space is data. A full `.strip()` stored a different credential than the
    operator supplied and the connection failed its first query with nothing
    pointing at the cause (Devin Review on the PR).

    One rule, correct for every type: an env var is used verbatim (there is
    no trailing-newline artifact to clean), and a file loses only its
    terminal line ending.
    """

    def test_an_env_value_is_used_verbatim(self, monkeypatch):
        monkeypatch.setenv("SF_PASSWORD", " secret ")
        with (
            patch("cli.commands.admin_connection.api_post", return_value=_resp(201, {"id": "C"})),
            patch("cli.commands.admin_connection.api_put", return_value=_resp(204)) as put,
        ):
            result = runner.invoke(
                app,
                [
                    "admin",
                    "connection",
                    "add",
                    "--name",
                    "sf",
                    "--source-type",
                    "snowflake",
                    "--config",
                    json.dumps(_SF_CONFIG),
                    "--token-env",
                    "SF_PASSWORD",
                ],
            )
        assert result.exit_code == 0, result.output
        assert put.call_args.kwargs["json"] == {"value": " secret "}

    def test_a_file_loses_only_its_terminal_newline(self, tmp_path):
        f = tmp_path / "pw.txt"
        f.write_text(" secret \n")
        with (
            patch("cli.commands.admin_connection.api_post", return_value=_resp(201, {"id": "C"})),
            patch("cli.commands.admin_connection.api_put", return_value=_resp(204)) as put,
        ):
            result = runner.invoke(
                app,
                [
                    "admin",
                    "connection",
                    "add",
                    "--name",
                    "sf",
                    "--source-type",
                    "snowflake",
                    "--config",
                    json.dumps(_SF_CONFIG),
                    "--token-file",
                    str(f),
                ],
            )
        assert result.exit_code == 0, result.output
        assert put.call_args.kwargs["json"] == {"value": " secret "}

    def test_a_pem_keeps_its_interior_newlines(self, tmp_path):
        pem = "-----BEGIN PRIVATE KEY-----\nabc\ndef\n-----END PRIVATE KEY-----\n"
        f = tmp_path / "key.pem"
        f.write_text(pem)
        with (
            patch("cli.commands.admin_connection.api_post", return_value=_resp(201, {"id": "C"})),
            patch("cli.commands.admin_connection.api_put", return_value=_resp(204)) as put,
        ):
            result = runner.invoke(
                app,
                [
                    "admin",
                    "connection",
                    "add",
                    "--name",
                    "sf",
                    "--source-type",
                    "snowflake",
                    "--config",
                    json.dumps(_SF_CONFIG),
                    "--token-file",
                    str(f),
                ],
            )
        assert result.exit_code == 0, result.output
        assert put.call_args.kwargs["json"]["value"] == pem.removesuffix("\n")

    def test_a_whitespace_only_env_var_still_counts_as_unset(self, monkeypatch):
        """Verbatim is about the VALUE, not about whether the variable was
        set — " " almost certainly means the operator got the wrong name."""
        monkeypatch.setenv("SF_PASSWORD", "   ")
        with patch("cli.commands.admin_connection.api_post") as post:
            result = runner.invoke(
                app,
                [
                    "admin",
                    "connection",
                    "add",
                    "--name",
                    "sf",
                    "--source-type",
                    "snowflake",
                    "--config",
                    json.dumps(_SF_CONFIG),
                    "--token-env",
                    "SF_PASSWORD",
                ],
            )
        assert result.exit_code == 1
        post.assert_not_called()


class TestStdinCanOnlyBeReadOnce:
    """`--config-file -` and `--token-file -` both advertise stdin, but a
    process has one undelimited input stream: the config read consumed all
    of it and the credential read then found nothing, so the connection was
    never created and the error blamed an empty "-" (Devin Review on the
    PR)."""

    def test_both_reading_stdin_is_refused_before_either_read(self):
        with patch("cli.commands.admin_connection.api_post") as post:
            result = runner.invoke(
                app,
                [
                    "admin",
                    "connection",
                    "add",
                    "--name",
                    "kbc",
                    "--config-file",
                    "-",
                    "--token-file",
                    "-",
                ],
                input='{"stack_url":"https://connection.example.com"}\n',
            )
        assert result.exit_code == 1
        post.assert_not_called()
        assert "cannot both read stdin" in result.output
        # …and it says how to proceed, rather than only what is wrong.
        assert "--token-env" in result.output

    def test_one_of_them_on_stdin_is_fine(self, tmp_path):
        f = tmp_path / "tok.txt"
        f.write_text("tok\n")
        with (
            patch("cli.commands.admin_connection.api_post", return_value=_resp(201, {"id": "C"})),
            patch("cli.commands.admin_connection.api_put", return_value=_resp(204)) as put,
        ):
            result = runner.invoke(
                app,
                [
                    "admin",
                    "connection",
                    "add",
                    "--name",
                    "kbc",
                    "--config-file",
                    "-",
                    "--token-file",
                    str(f),
                ],
                input='{"stack_url":"https://connection.example.com"}\n',
            )
        assert result.exit_code == 0, result.output
        assert put.call_args.kwargs["json"] == {"value": "tok"}


class TestAFailedCredentialWriteIsRecoverable:
    """`add` creates the row and then stores the credential — two calls,
    because the API has no endpoint doing both, so it cannot be atomic
    (Devin Review on the PR).

    What it can be is recoverable: the connection is left in the same
    credential-less state that omitting the credential produces, which is
    supported. So the failure has to name the id and the command that
    finishes the job, not just report a secret error.
    """

    def test_the_failure_names_the_connection_and_the_next_step(self, monkeypatch):
        monkeypatch.setenv("SF_KEY", "pem")
        with (
            patch("cli.commands.admin_connection.api_post", return_value=_resp(201, {"id": "CONN9"})),
            patch("cli.commands.admin_connection.api_put", return_value=_resp(500, text="boom")),
        ):
            result = runner.invoke(
                app,
                [
                    "admin",
                    "connection",
                    "add",
                    "--name",
                    "sf",
                    "--source-type",
                    "snowflake",
                    "--config",
                    json.dumps(_SF_CONFIG),
                    "--token-env",
                    "SF_KEY",
                ],
            )
        assert result.exit_code == 1
        assert "CONN9 was created" in result.output
        assert "agnes admin connection secret CONN9" in result.output
        assert "agnes admin connection remove CONN9" in result.output


class TestSpecsCommand:
    def test_lists_every_registered_type(self):
        from src.connection_specs import connection_source_types

        result = runner.invoke(app, ["admin", "connection", "specs"])
        assert result.exit_code == 0, result.output
        for name in connection_source_types():
            assert name in result.output

    def test_single_type_shows_required_and_credential(self):
        result = runner.invoke(app, ["admin", "connection", "specs", "--source-type", "snowflake"])
        assert result.exit_code == 0, result.output
        assert "account" in result.output
        assert "credential" in result.output

    def test_json_output_is_machine_readable(self):
        result = runner.invoke(app, ["admin", "connection", "specs", "--source-type", "snowflake", "--json"])
        assert result.exit_code == 0, result.output
        parsed = json.loads(result.output)
        assert parsed["snowflake"]["required"] == ["account", "user", "database", "warehouse"]

    def test_unknown_type_exits_nonzero(self):
        result = runner.invoke(app, ["admin", "connection", "specs", "--source-type", "oracle"])
        assert result.exit_code == 1
        assert "unknown source_type" in result.output

    def test_it_makes_no_http_call(self):
        """Purely local — the specs are compiled into the CLI, so this works
        with no server reachable at all."""
        with patch("cli.commands.admin_connection.api_get") as get:
            result = runner.invoke(app, ["admin", "connection", "specs"])
        assert result.exit_code == 0, result.output
        get.assert_not_called()


class TestANonDefaultRowThatNothingWouldConsult:
    """`connectors/{snowflake,databricks,bigquery}` resolve their settings
    with a bare `resolve_source_connection(type)` — the DEFAULT row — so a
    non-default row of those types is registered, listed, and never
    consulted. Reporting plain success for it reports success for a
    connection that cannot serve a query (Devin Review on the PR).

    A warning, not a refusal: pre-creating a row and promoting it later is
    legitimate, and `--default` is right there.
    """

    def _add(self, source_type, config, *extra):
        with patch("cli.commands.admin_connection.api_post", return_value=_resp(201, {"id": "C"})):
            return runner.invoke(
                app,
                [
                    "admin",
                    "connection",
                    "add",
                    "--name",
                    "x",
                    "--source-type",
                    source_type,
                    "--config",
                    json.dumps(config),
                    *extra,
                ],
            )

    def test_a_default_only_type_warns(self):
        result = self._add("snowflake", _SF_CONFIG)
        assert result.exit_code == 0, result.output
        assert "never consulted" in result.output
        assert "--default" in result.output

    def test_passing_default_silences_it(self):
        result = self._add("snowflake", _SF_CONFIG, "--default")
        assert result.exit_code == 0, result.output
        assert "never consulted" not in result.output

    def test_keboola_does_not_warn(self):
        """A Keboola registration can pin its own connection id, so a
        non-default row is reachable."""
        result = self._add("keboola", {"stack_url": "https://connection.example.com"})
        assert result.exit_code == 0, result.output
        assert "never consulted" not in result.output

    def test_it_also_fires_when_a_credential_was_stored(self, monkeypatch):
        """The warning is about reachability, not about the credential — the
        early-return success path needs it too."""
        monkeypatch.setenv("SF_KEY", "pem")
        with (
            patch("cli.commands.admin_connection.api_post", return_value=_resp(201, {"id": "C"})),
            patch("cli.commands.admin_connection.api_put", return_value=_resp(204)),
        ):
            result = runner.invoke(
                app,
                [
                    "admin",
                    "connection",
                    "add",
                    "--name",
                    "sf",
                    "--source-type",
                    "snowflake",
                    "--config",
                    json.dumps(_SF_CONFIG),
                    "--token-env",
                    "SF_KEY",
                ],
            )
        assert result.exit_code == 0, result.output
        assert "never consulted" in result.output

    def test_sharepoint_does_not_warn(self):
        """`resolve_sharepoint_settings(connection)` takes an explicit row —
        SharePoint never asks for "the default" — so warning about it called
        a working connection unreachable (Devin Review on the PR). The flag's
        default was the wrong way round; `test_connection_specs_fields.py`
        now derives the true set from the source tree."""
        result = self._add("sharepoint", {"tenant_id": "t", "client_id": "c"})
        assert result.exit_code == 0, result.output
        assert "never consulted" not in result.output
