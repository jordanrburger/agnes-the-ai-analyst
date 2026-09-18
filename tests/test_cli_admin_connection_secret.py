"""Tests for `agnes admin connection secret` (Task 4 of the semantic-layer
source-connections work).

The token is NEVER accepted as an argv option — it must come from a hidden
interactive prompt (`typer.prompt("Token", hide_input=True)`), mirroring the
security rule enforced elsewhere in the CLI (`.claude/skills/agnes-conventions/
references/security.md`: never put secrets on argv). `--remove` clears the
secret instead, with `--kind` selecting which vault secret (`storage`,
`master`, or — since #2438 — `passphrase`) the PUT/DELETE targets — see
Task 3's server-side contract
(`PUT/DELETE /api/admin/source-connections/{id}/secret`).
"""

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


def _resp(status_code=200, json_data=None, text=""):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_data if json_data is not None else {}
    r.text = text
    return r


class TestSetSecret:
    def test_set_master_secret_via_hidden_prompt(self):
        with patch(
            "cli.commands.admin_connection.api_put",
            return_value=_resp(200),
        ) as put:
            result = runner.invoke(
                app,
                ["admin", "connection", "secret", "CONN", "--kind", "master"],
                input="tok\n",
            )
        assert result.exit_code == 0, result.output
        put.assert_called_once_with(
            "/api/admin/source-connections/CONN/secret",
            json={"value": "tok", "kind": "master"},
        )
        assert "master" in result.output

    def test_set_defaults_to_storage_kind(self):
        with patch(
            "cli.commands.admin_connection.api_put",
            return_value=_resp(200),
        ) as put:
            result = runner.invoke(
                app,
                ["admin", "connection", "secret", "CONN"],
                input="tok\n",
            )
        assert result.exit_code == 0, result.output
        put.assert_called_once_with(
            "/api/admin/source-connections/CONN/secret",
            json={"value": "tok", "kind": "storage"},
        )

    def test_token_never_accepted_as_argv_option(self):
        """The token must not be settable via a CLI flag — no `--token` on
        this command. Passing one should fail argument parsing, not be
        silently accepted."""
        with patch("cli.commands.admin_connection.api_put", return_value=_resp(200)):
            result = runner.invoke(
                app,
                ["admin", "connection", "secret", "CONN", "--kind", "master", "--token", "tok"],
            )
        assert result.exit_code != 0

    def test_set_passphrase_kind(self):
        """#2438: a Snowflake key-pair passphrase is per connection, so it
        goes to this connection's own slot — not to the one instance-global
        SNOWFLAKE_PRIVATE_KEY_PASSPHRASE secret a second connection would
        overwrite."""
        with patch(
            "cli.commands.admin_connection.api_put",
            return_value=_resp(200),
        ) as put:
            result = runner.invoke(
                app,
                ["admin", "connection", "secret", "CONN", "--kind", "passphrase"],
                input="shh\n",
            )
        assert result.exit_code == 0, result.output
        put.assert_called_once_with(
            "/api/admin/source-connections/CONN/secret",
            json={"value": "shh", "kind": "passphrase"},
        )

    def test_the_passphrase_prompt_says_passphrase(self):
        """The prompt is the only label the operator sees; "Token" for a
        passphrase is how the wrong secret gets pasted."""
        with patch("cli.commands.admin_connection.api_put", return_value=_resp(200)):
            result = runner.invoke(
                app,
                ["admin", "connection", "secret", "CONN", "--kind", "passphrase"],
                input="shh\n",
            )
        assert result.exit_code == 0, result.output
        assert "Passphrase" in result.output

    def test_invalid_kind_rejected(self):
        with patch("cli.commands.admin_connection.api_put") as put:
            result = runner.invoke(
                app,
                ["admin", "connection", "secret", "CONN", "--kind", "bogus"],
                input="tok\n",
            )
        assert result.exit_code != 0
        put.assert_not_called()

    def test_error_response_surfaces_and_exits_nonzero(self):
        with patch(
            "cli.commands.admin_connection.api_put",
            return_value=_resp(400, {"detail": "bad kind"}),
        ):
            result = runner.invoke(
                app,
                ["admin", "connection", "secret", "CONN", "--kind", "master"],
                input="tok\n",
            )
        assert result.exit_code != 0
        assert "bad kind" in result.output


class TestEmptyPassphrase:
    """A blank passphrase is a real value for this kind: "this connection's
    key is not encrypted", which is a different state from having no
    per-connection setting at all (the latter falls back to the legacy
    instance-wide secret). So the prompt has to accept a bare Enter — see
    `app.secrets_vault.passphrase_secret_key` for the three states."""

    def test_a_bare_enter_stores_an_empty_passphrase(self):
        with patch("cli.commands.admin_connection.api_put", return_value=_resp(204)) as put:
            result = runner.invoke(
                app,
                ["admin", "connection", "secret", "CONN", "--kind", "passphrase"],
                input="\n",
            )
        assert result.exit_code == 0, result.output
        put.assert_called_once_with(
            "/api/admin/source-connections/CONN/secret",
            json={"value": "", "kind": "passphrase"},
        )

    def test_an_empty_file_is_accepted_for_a_passphrase(self, tmp_path):
        """A genuinely empty file (or one holding just a newline) writes the
        empty passphrase. NOT a whitespace-only file — spaces are part of a
        passphrase, so " " means the passphrase is a space; see
        `TestPassphraseWhitespaceIsPreserved`."""
        f = tmp_path / "none.txt"
        f.write_text("\n")
        with patch("cli.commands.admin_connection.api_put", return_value=_resp(204)) as put:
            result = runner.invoke(
                app,
                ["admin", "connection", "secret", "CONN", "--kind", "passphrase", "--from-file", str(f)],
            )
        assert result.exit_code == 0, result.output
        assert put.call_args.kwargs["json"] == {"value": "", "kind": "passphrase"}

    def test_an_empty_file_is_still_refused_for_a_token(self, tmp_path):
        """The carve-out is passphrase-only — an empty storage token is a
        mistake, not a statement."""
        f = tmp_path / "empty.pem"
        f.write_text("   \n")
        with patch("cli.commands.admin_connection.api_put") as put:
            result = runner.invoke(
                app,
                ["admin", "connection", "secret", "CONN", "--from-file", str(f)],
            )
        assert result.exit_code != 0
        put.assert_not_called()


class TestWarnsWhenTheTypeIgnoresItsSlot:
    """`--kind storage` on a type with no credential of its own.

    `add --token` refuses this outright, but `secret` takes an id rather
    than a source type, and the write is already accepted today — so this
    warns instead of refusing, which would break a script that does it.
    """

    def test_bigquery_gets_a_warning_after_the_store(self):
        with (
            patch("cli.commands.admin_connection.api_put", return_value=_resp(200)),
            patch(
                "cli.commands.admin_connection.api_get",
                return_value=_resp(200, {"id": "CONN", "source_type": "bigquery"}),
            ),
        ):
            result = runner.invoke(app, ["admin", "connection", "secret", "CONN"], input="tok\n")
        assert result.exit_code == 0, result.output
        assert "Stored storage secret" in result.output
        assert "no credential of its own" in result.output
        assert "BIGQUERY_SERVICE_ACCOUNT_JSON" in result.output

    def test_snowflake_gets_no_warning(self):
        with (
            patch("cli.commands.admin_connection.api_put", return_value=_resp(200)),
            patch(
                "cli.commands.admin_connection.api_get",
                return_value=_resp(200, {"id": "CONN", "source_type": "snowflake"}),
            ),
        ):
            result = runner.invoke(app, ["admin", "connection", "secret", "CONN"], input="tok\n")
        assert result.exit_code == 0, result.output
        assert "no credential of its own" not in result.output

    def test_a_passphrase_write_is_never_warned_about(self):
        """The warning is about the STORAGE slot; a passphrase slot is read
        by the resolver regardless."""
        with (
            patch("cli.commands.admin_connection.api_put", return_value=_resp(200)),
            patch("cli.commands.admin_connection.api_get") as get,
        ):
            result = runner.invoke(
                app,
                ["admin", "connection", "secret", "CONN", "--kind", "passphrase"],
                input="shh\n",
            )
        assert result.exit_code == 0, result.output
        get.assert_not_called()

    def test_an_unreadable_row_never_breaks_a_successful_store(self):
        """The secret is already stored by the time the lookup runs, so a
        failing lookup must not turn a success into an error."""
        with (
            patch("cli.commands.admin_connection.api_put", return_value=_resp(200)),
            patch("cli.commands.admin_connection.api_get", side_effect=RuntimeError("network down")),
        ):
            result = runner.invoke(app, ["admin", "connection", "secret", "CONN"], input="tok\n")
        assert result.exit_code == 0, result.output
        assert "Stored storage secret" in result.output


class TestRemoveSecret:
    def test_remove_master_secret(self):
        with patch(
            "cli.commands.admin_connection.api_delete",
            return_value=_resp(204),
        ) as delete:
            result = runner.invoke(
                app,
                ["admin", "connection", "secret", "CONN", "--remove", "--kind", "master"],
            )
        assert result.exit_code == 0, result.output
        delete.assert_called_once_with(
            "/api/admin/source-connections/CONN/secret",
            params={"kind": "master"},
        )
        assert "master" in result.output

    def test_remove_passphrase_secret(self):
        with patch(
            "cli.commands.admin_connection.api_delete",
            return_value=_resp(204),
        ) as delete:
            result = runner.invoke(
                app,
                ["admin", "connection", "secret", "CONN", "--remove", "--kind", "passphrase"],
            )
        assert result.exit_code == 0, result.output
        delete.assert_called_once_with(
            "/api/admin/source-connections/CONN/secret",
            params={"kind": "passphrase"},
        )

    def test_remove_defaults_to_storage_kind(self):
        with patch(
            "cli.commands.admin_connection.api_delete",
            return_value=_resp(204),
        ) as delete:
            result = runner.invoke(
                app,
                ["admin", "connection", "secret", "CONN", "--remove"],
            )
        assert result.exit_code == 0, result.output
        delete.assert_called_once_with(
            "/api/admin/source-connections/CONN/secret",
            params={"kind": "storage"},
        )

    def test_remove_error_response_surfaces_and_exits_nonzero(self):
        with patch(
            "cli.commands.admin_connection.api_delete",
            return_value=_resp(404, {"detail": "not found"}),
        ):
            result = runner.invoke(
                app,
                ["admin", "connection", "secret", "CONN", "--remove", "--kind", "master"],
            )
        assert result.exit_code != 0
        assert "not found" in result.output


class TestAStructuredErrorDetail:
    """A16 (#1707): the refusal path answers `detail` as an object.

    `_fail` json-dumped anything that was not a string, so the sentence the
    server now composes reached the terminal as a JSON blob with an escaped
    em-dash — and dragged the raw `upstream` wire text back in front of the
    user, which is the thing the fix moved out of the message.
    """

    DETAIL = {
        "error": "storage_api_error",
        "message": "Keboola connection.example.com does not recognize this master token.",
        "upstream": 'GET https://connection.example.com/v2/storage/tokens/verify -> HTTP 401: {"code": "x"}',
    }

    def test_the_message_is_printed_and_the_upstream_text_is_not(self):
        with patch(
            "cli.commands.admin_connection.api_put",
            return_value=_resp(400, {"detail": self.DETAIL}),
        ):
            result = runner.invoke(
                app,
                ["admin", "connection", "secret", "CONN", "--kind", "master"],
                input="tok\n",
            )
        assert result.exit_code != 0
        assert "does not recognize this master token" in result.output
        assert "upstream" not in result.output
        assert "tokens/verify" not in result.output
        # Not a JSON blob: no quoted keys, no escaped punctuation.
        assert '"message"' not in result.output

    def test_a_detail_without_a_message_falls_back_to_the_error_code(self):
        with patch(
            "cli.commands.admin_connection.api_put",
            return_value=_resp(400, {"detail": {"error": "connection_change_affects_registrations"}}),
        ):
            result = runner.invoke(
                app,
                ["admin", "connection", "secret", "CONN"],
                input="tok\n",
            )
        assert result.exit_code != 0
        assert "connection_change_affects_registrations" in result.output

    def test_a_plain_string_detail_is_unchanged(self):
        with patch(
            "cli.commands.admin_connection.api_delete",
            return_value=_resp(404, {"detail": "connection_not_found"}),
        ):
            result = runner.invoke(
                app,
                ["admin", "connection", "secret", "CONN", "--remove"],
            )
        assert result.exit_code != 0
        assert "connection_not_found" in result.output


class TestFromFile:
    """`--from-file` exists for multiline secrets — a SharePoint combined
    cert+key PEM cannot travel through the single-line hidden prompt. A file
    PATH on argv is fine (the security rule bans the secret VALUE on argv)."""

    def test_from_file_reads_the_file_and_skips_the_prompt(self, tmp_path):
        pem = "-----BEGIN CERTIFICATE-----\nabc\n-----END CERTIFICATE-----\n-----BEGIN PRIVATE KEY-----\nxyz\n-----END PRIVATE KEY-----\n"
        f = tmp_path / "combined.pem"
        f.write_text(pem)
        with patch(
            "cli.commands.admin_connection.api_put",
            return_value=_resp(204),
        ) as put:
            result = runner.invoke(
                app,
                ["admin", "connection", "secret", "CONN", "--from-file", str(f)],
            )
        assert result.exit_code == 0, result.output
        put.assert_called_once_with(
            "/api/admin/source-connections/CONN/secret",
            json={"value": pem.strip(), "kind": "storage"},
        )

    def test_from_file_dash_reads_stdin(self):
        with patch(
            "cli.commands.admin_connection.api_put",
            return_value=_resp(204),
        ) as put:
            result = runner.invoke(
                app,
                ["admin", "connection", "secret", "CONN", "--from-file", "-"],
                input="line1\nline2\n",
            )
        assert result.exit_code == 0, result.output
        put.assert_called_once_with(
            "/api/admin/source-connections/CONN/secret",
            json={"value": "line1\nline2", "kind": "storage"},
        )

    def test_missing_file_fails_cleanly_naming_the_path(self, tmp_path):
        with patch("cli.commands.admin_connection.api_put") as put:
            result = runner.invoke(
                app,
                ["admin", "connection", "secret", "CONN", "--from-file", str(tmp_path / "nope.pem")],
            )
        assert result.exit_code != 0
        assert "nope.pem" in result.output
        put.assert_not_called()

    def test_empty_file_is_refused(self, tmp_path):
        f = tmp_path / "empty.pem"
        f.write_text("   \n")
        with patch("cli.commands.admin_connection.api_put") as put:
            result = runner.invoke(
                app,
                ["admin", "connection", "secret", "CONN", "--from-file", str(f)],
            )
        assert result.exit_code != 0
        put.assert_not_called()

    def test_from_file_with_remove_is_refused(self, tmp_path):
        f = tmp_path / "combined.pem"
        f.write_text("x")
        with patch("cli.commands.admin_connection.api_delete") as delete:
            result = runner.invoke(
                app,
                ["admin", "connection", "secret", "CONN", "--remove", "--from-file", str(f)],
            )
        assert result.exit_code != 0
        delete.assert_not_called()


class TestPassphraseWhitespaceIsPreserved:
    """A passphrase is an exact byte sequence, so a leading or trailing
    SPACE is part of it (Devin Review on the PR).

    `--from-file` used to `.strip()` every kind, which silently stored a
    different passphrase than the key was encrypted with — and the key then
    failed to load with nothing pointing at the cause. Only the file's
    terminal line ending comes off now.
    """

    def test_surrounding_spaces_survive(self, tmp_path):
        f = tmp_path / "pp.txt"
        f.write_text(" secret \n")
        with patch("cli.commands.admin_connection.api_put", return_value=_resp(204)) as put:
            result = runner.invoke(
                app,
                ["admin", "connection", "secret", "CONN", "--kind", "passphrase", "--from-file", str(f)],
            )
        assert result.exit_code == 0, result.output
        assert put.call_args.kwargs["json"] == {"value": " secret ", "kind": "passphrase"}

    def test_a_crlf_ending_also_comes_off(self, tmp_path):
        f = tmp_path / "pp.txt"
        f.write_bytes(b" secret \r\n")
        with patch("cli.commands.admin_connection.api_put", return_value=_resp(204)) as put:
            result = runner.invoke(
                app,
                ["admin", "connection", "secret", "CONN", "--kind", "passphrase", "--from-file", str(f)],
            )
        assert result.exit_code == 0, result.output
        assert put.call_args.kwargs["json"]["value"] == " secret "

    def test_a_file_with_no_trailing_newline_is_verbatim(self, tmp_path):
        f = tmp_path / "pp.txt"
        f.write_text(" secret ")
        with patch("cli.commands.admin_connection.api_put", return_value=_resp(204)) as put:
            result = runner.invoke(
                app,
                ["admin", "connection", "secret", "CONN", "--kind", "passphrase", "--from-file", str(f)],
            )
        assert result.exit_code == 0, result.output
        assert put.call_args.kwargs["json"]["value"] == " secret "

    def test_a_storage_credential_follows_the_same_rule(self, tmp_path):
        """No carve-out any more: the `storage` slot also holds a Snowflake
        PASSWORD, whose surrounding space is data, so full-trimming
        everything-but-passphrase was the wrong shape (Devin Review, second
        round on this). One rule — only the terminal line ending."""
        f = tmp_path / "pw.txt"
        f.write_text("  secret  \n")
        with patch("cli.commands.admin_connection.api_put", return_value=_resp(204)) as put:
            result = runner.invoke(
                app,
                ["admin", "connection", "secret", "CONN", "--from-file", str(f)],
            )
        assert result.exit_code == 0, result.output
        assert put.call_args.kwargs["json"]["value"] == "  secret  "

    def test_a_whitespace_only_passphrase_file_is_kept_not_refused(self, tmp_path):
        """ " " is a legitimate passphrase; the empty-file refusal must not
        eat it (it applies to the other kinds)."""
        f = tmp_path / "pp.txt"
        f.write_text(" \n")
        with patch("cli.commands.admin_connection.api_put", return_value=_resp(204)) as put:
            result = runner.invoke(
                app,
                ["admin", "connection", "secret", "CONN", "--kind", "passphrase", "--from-file", str(f)],
            )
        assert result.exit_code == 0, result.output
        assert put.call_args.kwargs["json"]["value"] == " "
