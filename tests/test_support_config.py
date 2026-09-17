"""The ``support`` config block — resolution and its two secrets.

The guards under test, each of which protects against something real:

* **Secrets are environment-only.** ``intake_secret`` / ``push_secret`` keys
  in ``instance.yaml`` are ignored outright rather than used as a fallback,
  because the overlay is admin-writable at runtime through
  ``/admin/server-config``. A fallback would mean an admin could set the
  credential that authenticates the external tracker to this instance by
  typing it into a form, and could read it back out of the same form.
* **A blank or whitespace secret is no secret.** An operator who exports the
  variable empty has configured nothing, and a receiver that accepted ``""``
  as "configured" would authenticate any caller sending an empty bearer.
* **``configured()`` means the inbound path can work**, which is the push
  secret alone. It deliberately does NOT require ``intake_url``: an instance
  can receive changes without sending anything, and conflating the two would
  404 the receiver on an instance that is only mirroring inbound.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

import pytest

from app import support_config

#: Long enough to clear `support_config.MIN_SECRET_LENGTH`. Every test that
#: wants a VALID secret must use one, or the length floor refuses it and the
#: test fails for a reason it is not about.
LONG_SECRET = "s3cret-" + "x" * 32


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in (
        "AGNES_SUPPORT_INTAKE_URL",
        "AGNES_SUPPORT_INTAKE_SECRET",
        "AGNES_SUPPORT_PUSH_SECRET",
        "AGNES_SUPPORT_CUTOVER_AT",
        "AGNES_SUPPORT_RETRY_INTERVAL",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def config(monkeypatch):
    """Install a fake ``instance.yaml`` section and hand back a mutator."""

    section: dict = {}

    def fake_get_value(*path, default=None):
        if path and path[0] == "support":
            node: object = section
            for key in path[1:]:
                if not isinstance(node, dict) or key not in node:
                    return default
                node = node[key]
            return node
        return default

    monkeypatch.setattr(support_config, "_get_value", fake_get_value)
    return section


class TestSecretsAreEnvironmentOnly:
    def test_push_secret_comes_from_the_environment(self, monkeypatch, config):
        monkeypatch.setenv("AGNES_SUPPORT_PUSH_SECRET", LONG_SECRET)
        assert support_config.push_secret() == LONG_SECRET

    def test_a_push_secret_in_instance_yaml_is_ignored(self, config):
        """Not a fallback. The overlay is admin-writable at runtime."""
        config["push_secret"] = "from-the-yaml"
        assert support_config.push_secret() == ""

    def test_an_intake_secret_in_instance_yaml_is_ignored(self, config):
        config["intake_secret"] = "from-the-yaml"
        assert support_config.intake_secret() == ""

    @pytest.mark.parametrize("value", ["", "   ", "\n", "\t "])
    def test_a_blank_secret_is_no_secret(self, monkeypatch, config, value):
        monkeypatch.setenv("AGNES_SUPPORT_PUSH_SECRET", value)
        assert support_config.push_secret() == ""
        assert support_config.configured() is False

    def test_surrounding_whitespace_is_stripped(self, monkeypatch, config):
        """A trailing newline is what `export X=$(cat file)` leaves behind."""
        monkeypatch.setenv("AGNES_SUPPORT_PUSH_SECRET", f"  {LONG_SECRET}\n")
        assert support_config.push_secret() == LONG_SECRET


class TestTheLengthFloor:
    """A secret short enough to have been typed is treated as unset.

    The receiver can rewrite the status and whole comment thread of every
    report on the instance and is not rate-limited, so the secret is the
    only thing in front of that authority. Same floor ``APPS_RUNNER_TOKEN``
    applies to the other machine-to-machine secret in this codebase.
    """

    @pytest.mark.parametrize("value", ["test", "hunter2", "push-secret-for-tests", "a" * 31])
    def test_a_short_secret_is_refused_and_fails_closed(self, monkeypatch, config, value, caplog):
        monkeypatch.setenv("AGNES_SUPPORT_PUSH_SECRET", value)

        assert support_config.push_secret() == ""
        assert support_config.configured() is False, "a short secret must leave the feature OFF (503), never half-on"

    def test_the_warning_names_the_variable_and_how_to_fix_it(self, monkeypatch, config, caplog):
        """Failing closed silently is its own bug: the operator set the thing
        and would see a 503 with no explanation."""
        support_config._warned.clear()
        monkeypatch.setenv("AGNES_SUPPORT_PUSH_SECRET", "too-short")

        with caplog.at_level(logging.WARNING):
            support_config.push_secret()

        assert "AGNES_SUPPORT_PUSH_SECRET" in caplog.text
        assert "token_urlsafe" in caplog.text

    def test_exactly_the_floor_is_accepted(self, monkeypatch, config):
        """Boundary, in the direction that matters: a generated secret must
        not be refused."""
        at_floor = "a" * support_config.MIN_SECRET_LENGTH
        monkeypatch.setenv("AGNES_SUPPORT_PUSH_SECRET", at_floor)
        assert support_config.push_secret() == at_floor

    def test_a_real_generated_secret_passes(self, monkeypatch, config):
        import secrets as _secrets

        generated = _secrets.token_urlsafe(32)
        monkeypatch.setenv("AGNES_SUPPORT_PUSH_SECRET", generated)
        assert support_config.push_secret() == generated

    def test_the_floor_applies_to_the_outbound_secret_too(self, monkeypatch, config):
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", "short")
        assert support_config.intake_secret() == ""


class TestConfigured:
    def test_unconfigured_by_default(self, config):
        assert support_config.configured() is False

    def test_the_push_secret_alone_configures_the_inbound_path(self, monkeypatch, config):
        """Deliberately not `and intake_url`.

        An instance may receive changes without sending anything. Requiring
        both would turn the receiver off on an instance that is configured
        purely to mirror inbound.
        """
        monkeypatch.setenv("AGNES_SUPPORT_PUSH_SECRET", LONG_SECRET)
        assert support_config.configured() is True

    def test_an_intake_url_alone_does_not_configure_the_receiver(self, monkeypatch, config):
        config["intake_url"] = "https://tracker.example.com/hook"
        assert support_config.configured() is False


class TestPlainValues:
    def test_intake_url_reads_the_config_and_strips(self, config):
        config["intake_url"] = "  https://tracker.example.com/hook  "
        assert support_config.intake_url() == "https://tracker.example.com/hook"

    def test_intake_url_env_overrides_the_config(self, monkeypatch, config):
        config["intake_url"] = "https://from-yaml.example.com"
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "https://from-env.example.com")
        assert support_config.intake_url() == "https://from-env.example.com"

    def test_missing_intake_url_is_empty(self, config):
        assert support_config.intake_url() == ""


class TestCutoverAt:
    def test_absent_cutover_is_none(self, config):
        assert support_config.cutover_at() is None

    def test_a_date_is_read_as_utc_midnight(self, config):
        config["cutover_at"] = "2026-09-17"
        assert support_config.cutover_at() == datetime(2026, 9, 17, tzinfo=UTC)

    def test_a_naive_timestamp_is_assumed_utc(self, config):
        """Never local time.

        The value is compared against `created_at`, which Postgres stores
        with a timezone. Reading a naive string as the server's local time
        would move the cutover by hours depending on where the container
        runs, and the reports either side of it are the ones that do or do
        not get filed.
        """
        config["cutover_at"] = "2026-09-17T08:30:00"
        assert support_config.cutover_at() == datetime(2026, 9, 17, 8, 30, tzinfo=UTC)

    def test_an_explicit_offset_is_honored(self, config):
        config["cutover_at"] = "2026-09-17T08:30:00+02:00"
        assert support_config.cutover_at().astimezone(UTC) == datetime(2026, 9, 17, 6, 30, tzinfo=UTC)

    def test_an_unparseable_cutover_is_none_and_does_not_raise(self, config, caplog):
        """Fail to the safe side and say so.

        `None` means "no cutover configured", which the sender treats as
        "file nothing" rather than "file everything" -- so a typo costs an
        operator a silent no-op they can find in the log, not a backfill
        that mails every historical reporter.
        """
        config["cutover_at"] = "last Tuesday"
        assert support_config.cutover_at() is None
        assert "cutover_at" in caplog.text


class TestRetryInterval:
    def test_default_when_absent(self, config):
        assert support_config.retry_interval_seconds() == support_config.DEFAULT_RETRY_INTERVAL_SECONDS

    def test_reads_an_integer(self, config):
        config["retry_interval"] = 900
        assert support_config.retry_interval_seconds() == 900

    def test_reads_a_numeric_string(self, config):
        config["retry_interval"] = "900"
        assert support_config.retry_interval_seconds() == 900

    @pytest.mark.parametrize("value", [0, -1, "nonsense", None, ""])
    def test_a_nonsense_interval_falls_back_to_the_default(self, config, value):
        """A zero or negative interval would busy-loop the retry worker."""
        config["retry_interval"] = value
        assert support_config.retry_interval_seconds() == support_config.DEFAULT_RETRY_INTERVAL_SECONDS
