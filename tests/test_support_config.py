"""The ``support`` config block — resolution and its two secrets.

The guards under test, each of which protects against something real:

* **Secrets resolve environment, then vault, never ``instance.yaml``.**
  ``intake_secret`` / ``push_secret`` keys in ``instance.yaml`` are ignored
  outright, because that overlay is readable back out of the same
  ``/admin/server-config`` form that writes it. The write-only vault is the
  fallback, and a non-blank environment value always wins over it, even one
  the length floor then refuses: the deployment that set it owns it.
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

#: Stored in the fake vault, reads back as unset: a row the key cannot decrypt.
UNREADABLE = object.__repr__(object())

#: The real vault seam, captured before the autouse fake below replaces it.
_REAL_VAULT_SECRET = support_config._vault_secret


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


@pytest.fixture(autouse=True)
def vault(monkeypatch):
    """A fake vault, empty unless a test fills it. Autouse so no test in this
    module reaches the real ``system_secrets`` repository by accident; the
    tests of ``_vault_secret`` itself restore the real seam explicitly."""
    store: dict[str, str] = {}

    def fake(name: str) -> str:
        if name not in support_config.SECRET_NAMES:
            raise ValueError(name)
        value = store.get(name) or ""
        return "" if value == UNREADABLE else value.strip()

    monkeypatch.setattr(support_config, "_vault_secret", fake)
    # A row "exists" when the test stored one, readable or not; the sentinel
    # UNREADABLE stands in for a row the current vault key cannot decrypt.
    monkeypatch.setattr(support_config, "vault_has_row", lambda name: name in store)
    return store


@pytest.fixture(autouse=True)
def _forget_warnings():
    """``support_config._warned`` is process-global, so a warn-once test only
    means anything on a clean set — and a test that leaves one behind silently
    disarms the next one. Module-wide rather than per-class: every warning in
    this module goes through that set."""
    support_config._warned.clear()
    yield
    support_config._warned.clear()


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


class TestSecretsNeverComeFromInstanceYaml:
    def test_push_secret_comes_from_the_environment(self, monkeypatch, config):
        monkeypatch.setenv("AGNES_SUPPORT_PUSH_SECRET", LONG_SECRET)
        assert support_config.push_secret() == LONG_SECRET

    def test_a_push_secret_in_instance_yaml_is_ignored(self, config):
        """Not a fallback. The overlay is readable back out of the form that writes it."""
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

    def test_a_value_between_whole_minutes_is_rounded_up_and_warned_about(self, config, caplog):
        """The editor refuses it, but a hand edit or the env can still carry
        one; the scheduler runs on whole minutes, so every reader gets the
        cadence that actually runs."""
        config["retry_interval"] = 90
        with caplog.at_level(logging.WARNING):
            assert support_config.retry_interval_seconds() == 120
        assert "using 120" in caplog.text


class TestTheOutboundGap:
    """An instance that mirrors nothing has to be able to say so (#2655).

    Production accepted issue reports for days, mirrored none of them, told
    the reporters nothing was wrong, and looked identical to an instance that
    was never meant to mirror. ``_post`` is silent on purpose — per-report
    logging would fill the log of every instance that never turns this on —
    so the answer is a description of the gap that surfaces ONCE, and a
    second surface (``/admin/issues``) that reads the same table.
    """

    def _configure(self, monkeypatch):
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "https://intake.example.com/x1")
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", LONG_SECRET)
        monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", "2026-09-19T00:00:00+00:00")

    def test_an_instance_with_nothing_set_names_every_variable(self, config):
        assert [name for name, _ in support_config.outbound_gap()] == [
            "AGNES_SUPPORT_INTAKE_URL",
            "AGNES_SUPPORT_INTAKE_SECRET",
            "AGNES_SUPPORT_CUTOVER_AT",
        ]

    def test_a_fully_configured_instance_has_no_gap(self, monkeypatch, config):
        self._configure(monkeypatch)
        assert support_config.outbound_gap() == []

    def test_a_short_secret_is_reported_as_missing_not_as_configured(self, monkeypatch, config):
        """The length floor fails CLOSED, so a secret an operator can see is
        set reads as absent. That is deliberate, and it is exactly the silent
        failure this reports: without it the gap would say the secret is
        there while nothing sends."""
        self._configure(monkeypatch)
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", "short")
        assert [name for name, _ in support_config.outbound_gap()] == ["AGNES_SUPPORT_INTAKE_SECRET"]

    def test_the_secret_hint_explains_why_a_set_value_reads_as_unset(self, monkeypatch, config):
        self._configure(monkeypatch)
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", "short")
        ((_, why),) = support_config.outbound_gap()
        assert str(support_config.MIN_SECRET_LENGTH) in why
        assert "UNSET" in why

    @pytest.mark.parametrize("url", ["http://intake.example.com/x1", "ftp://intake.example.com", "intake.example.com"])
    def test_a_url_the_sender_will_refuse_is_a_gap_not_a_configuration(self, monkeypatch, config, url):
        """`support_sender._refuse_cleartext` declines every non-https URL,
        so an instance with one sends exactly as much as an instance with
        none. Reporting it as configured is the same lie in the other
        direction, and it is the one shape where the variable IS set."""
        self._configure(monkeypatch)
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", url)
        ((name, why),) = support_config.outbound_gap()
        assert name == "AGNES_SUPPORT_INTAKE_URL"
        assert "not a usable https URL" in why, f"a set-but-refused URL must not read as absent: {why!r}"

    def test_the_sender_and_the_gap_cannot_disagree_about_a_usable_url(self):
        """One predicate, two callers. Split, they drifted: `outbound_gap`
        accepted any non-empty string while every send was refused."""
        from app.services import support_sender

        assert support_sender._refuse_cleartext("https://intake.example.com", op="file") is True
        assert support_sender._refuse_cleartext("http://intake.example.com", op="file") is False
        assert support_config.intake_url_is_usable("HTTPS://intake.example.com") is True
        assert support_config.intake_url_is_usable("http://intake.example.com") is False
        # The second drift (Devin review on #2672): the sender's own check is
        # a prefix test, so the transport underneath it is what refuses a
        # hostless URL. This predicate has to agree with BOTH.
        assert support_config.intake_url_is_usable("https://") is False

    def test_a_url_and_secret_without_a_cutover_is_still_a_gap(self, monkeypatch, config):
        """An instance with both credentials and no cutover mirrors exactly as
        much as one with neither: `_deliver_report` returns before it sends.
        Reporting it as configured would be the same lie one step later."""
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "https://intake.example.com/x1")
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", LONG_SECRET)
        assert [name for name, _ in support_config.outbound_gap()] == ["AGNES_SUPPORT_CUTOVER_AT"]


class TestTheUnconfiguredWarning:
    def _warnings(self, caplog) -> list[str]:
        return [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]

    def test_it_names_every_missing_variable(self, config, caplog):
        with caplog.at_level(logging.WARNING):
            support_config.warn_outbound_unconfigured()
        (said,) = self._warnings(caplog)
        for name in ("AGNES_SUPPORT_INTAKE_URL", "AGNES_SUPPORT_INTAKE_SECRET", "AGNES_SUPPORT_CUTOVER_AT"):
            assert name in said, f"{name} not named: {said!r}"

    def test_it_fires_once_not_per_report(self, config, caplog):
        with caplog.at_level(logging.WARNING):
            for _ in range(5):
                support_config.warn_outbound_unconfigured()
        assert len(self._warnings(caplog)) == 1

    def test_it_says_nothing_on_a_configured_instance(self, monkeypatch, config, caplog):
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "https://intake.example.com/x1")
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", LONG_SECRET)
        monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", "2026-09-19T00:00:00+00:00")
        with caplog.at_level(logging.WARNING):
            support_config.warn_outbound_unconfigured()
        assert self._warnings(caplog) == []

    def test_it_does_not_read_as_something_being_broken(self, config, caplog):
        """An instance that deliberately mirrors nowhere hits this too. The
        line has to close the question rather than send an operator looking
        for a fault, or it becomes a nag."""
        with caplog.at_level(logging.WARNING):
            support_config.warn_outbound_unconfigured()
        (said,) = self._warnings(caplog)
        assert "expected" in said and "nothing further will be logged" in said

    def test_setting_half_of_it_reports_the_half_that_is_left(self, monkeypatch, config, caplog):
        """`intake_url` and `cutover_at` are admin-writable at runtime, so a
        key that only recorded "something was missing" would go silent on the
        remainder for the life of the process."""
        with caplog.at_level(logging.WARNING):
            support_config.warn_outbound_unconfigured()
            monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "https://intake.example.com/x1")
            monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", LONG_SECRET)
            support_config.warn_outbound_unconfigured()
            support_config.warn_outbound_unconfigured()
        first, second = self._warnings(caplog)
        assert "AGNES_SUPPORT_INTAKE_URL" in first
        assert "AGNES_SUPPORT_INTAKE_URL" not in second
        assert "AGNES_SUPPORT_CUTOVER_AT" in second


class TestOutboundGapStructuralUrl:
    """What ``TestTheOutboundGap`` above does not cover.

    That class owns the gap's three-variable shape. This one owns what
    #2672 added: the constant that names the three, the ``instance.yaml``
    half of their resolution, and the URL's STRUCTURAL usability — a prefix
    test called ``https://`` configured while the guarded transport refused
    it for having no host.
    """

    def _names(self, gap):
        return [name for name, _ in gap]

    def test_nothing_configured_names_all_three(self, config):
        assert self._names(support_config.outbound_gap()) == list(support_config.OUTBOUND_ENV_NAMES)

    def test_the_url_and_cutover_are_read_from_instance_yaml_too(self, monkeypatch, config):
        """Only the secret is environment-only; the other two are not."""
        config["intake_url"] = "https://intake.example.com/x"
        config["cutover_at"] = "2026-01-01"
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", LONG_SECRET)
        assert support_config.outbound_gap() == []

    def test_an_unparseable_url_is_a_gap_rather_than_a_crash(self, monkeypatch, config):
        """`urlsplit` RAISES on a malformed authority rather than returning
        empty - an unbracketed IPv6 literal does it.

        The gap is read on a request path (the support bundle) and at
        scheduler boot, so letting that escape would turn a typo into a 500
        or a dead scheduler. Unparseable is not usable.
        """
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "https://[::1")
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", LONG_SECRET)
        monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", "2026-01-01")
        assert self._names(support_config.outbound_gap()) == ["AGNES_SUPPORT_INTAKE_URL"]
        assert support_config.outbound_can_reach_tracker() is False

    @pytest.mark.parametrize("url", ["https://h.example.com:bad/x", "https://h.example.com:99999/x"])
    def test_a_malformed_port_is_a_gap(self, monkeypatch, config, url):
        """The third drift, found by the Devin review on #2672.

        `urlsplit` parses the authority lazily, so `hostname` is happy with
        a port `httpx.URL` refuses outright (`InvalidURL: Invalid port`).
        Reading `parts.port` is what validates it, and an unusable port
        breaks every send while the diagnostic said `ok`.
        """
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", url)
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", LONG_SECRET)
        monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", "2026-01-01")
        assert self._names(support_config.outbound_gap()) == ["AGNES_SUPPORT_INTAKE_URL"]

    def test_a_valid_explicit_port_is_still_usable(self, monkeypatch, config):
        """The guard must not refuse a tracker on a non-default port."""
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "https://h.example.com:8443/x")
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", LONG_SECRET)
        monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", "2026-01-01")
        assert support_config.outbound_gap() == []

    @pytest.mark.parametrize("url", ["https://", "https:///path", "https://:8443/x"])
    def test_an_https_url_with_no_host_is_a_gap(self, monkeypatch, config, url):
        """The second drift, found by the Devin review on #2672.

        A prefix test called `https://` configured. The guarded transport
        parses the URL and refuses it with `missing_host`, so every send
        fails before reaching a tracker while both diagnostics said `ok` -
        the same lie as the http case, one layer further in.
        """
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", url)
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", LONG_SECRET)
        monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", "2026-01-01")
        assert self._names(support_config.outbound_gap()) == ["AGNES_SUPPORT_INTAKE_URL"]

    def test_a_url_the_gap_accepts_is_one_the_whole_send_path_accepts(self, monkeypatch, config):
        """Pinned against the real refusals, not against a copy of their rules.

        Both refusals are asserted, because the predicate drifted from each
        in turn: `support_sender._refuse_cleartext` (scheme) and
        `ssrf_safe_client.resolve_safe`'s structural checks (host). A test
        that restated either rule here would not have caught either drift.

        One-directional on purpose: an empty gap must imply both would
        accept. The converse does not hold and should not - `resolve_safe`
        also does DNS, and a doctor's verdict must not swing on whether name
        resolution works in the process asking.
        """
        from src.net.ssrf_safe_client import resolve_safe

        from app.services import support_sender

        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", LONG_SECRET)
        monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", "2026-01-01")
        for url in (
            "https://intake.example.com/x",
            "HTTPS://UP.example.com/x",
            "http://intake.example.com/x",
            "https://",
            "https:///path",
            "https://intake.example.com:bad/x",
            "https://intake.example.com:8443/x",
            "ftp://intake.example.com/x",
            "intake.example.com",
        ):
            monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", url)
            if support_config.outbound_gap() == []:
                assert support_sender._refuse_cleartext(url, op="test"), url
                # The structural half of the transport's verdict; DNS is
                # deliberately not part of the contract (see the docstring).
                ok, why, _ = resolve_safe(url, https_only=True)
                assert why not in ("missing_host", f"unsupported_scheme: {url.split(':')[0].lower()}"), (url, why)

    def test_a_non_https_url_cannot_reach_the_tracker(self, monkeypatch, config):
        """So the scheduler does not book a tick whose every send is refused."""
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "http://intake.example.com/x")
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", LONG_SECRET)
        assert support_config.outbound_can_reach_tracker() is False

    def test_every_name_carries_a_nonempty_reason(self, config):
        assert all(why.strip() for _, why in support_config.outbound_gap())


class TestOutboundIsUntouched:
    """Deliberately mirroring nowhere, versus half-configured and broken.

    ``outbound_gap`` alone cannot tell the two apart, and neither can the
    public accessors — a short secret and an unparseable cutover both read
    as absent through them. The new-instance doctor grades on this
    difference, and grading it wrong would mark the post-deploy smoke test
    on every instance that never wanted a mirror.
    """

    def test_nothing_set_is_untouched(self, config):
        assert support_config.outbound_is_untouched() is True

    @pytest.mark.parametrize(
        "name,value",
        [
            ("AGNES_SUPPORT_INTAKE_URL", "https://intake.example.com/x"),
            ("AGNES_SUPPORT_INTAKE_SECRET", LONG_SECRET),
            ("AGNES_SUPPORT_CUTOVER_AT", "2026-01-01"),
        ],
    )
    def test_any_one_setting_makes_it_touched(self, monkeypatch, config, name, value):
        monkeypatch.setenv(name, value)
        assert support_config.outbound_is_untouched() is False

    @pytest.mark.parametrize(
        "name,value",
        [
            ("AGNES_SUPPORT_INTAKE_SECRET", "short"),
            ("AGNES_SUPPORT_CUTOVER_AT", "last tuesday"),
        ],
    )
    def test_an_unusable_value_is_touched_not_untouched(self, monkeypatch, config, name, value):
        """The state the grading exists for: set, refused, and not a default."""
        monkeypatch.setenv(name, value)
        assert support_config.outbound_is_untouched() is False

    def test_instance_yaml_counts_as_touched(self, config):
        config["intake_url"] = "https://intake.example.com/x"
        assert support_config.outbound_is_untouched() is False

    def test_the_push_secret_alone_leaves_the_outbound_side_untouched(self, monkeypatch, config):
        """Receive-only is a real configuration, not a half-built mirror."""
        monkeypatch.setenv("AGNES_SUPPORT_PUSH_SECRET", LONG_SECRET)
        assert support_config.outbound_is_untouched() is True


class TestOutboundStatus:
    """The one verdict three surfaces read: the doctor check, the support
    bundle, and `agnes doctor` rendering that bundle.

    Owned here so a deploy gate and a bundle looking at one instance cannot
    disagree, and so the CLI - which has no access to this configuration -
    never re-grades a rule it cannot see the inputs to.
    """

    def test_fully_configured_is_ok(self, monkeypatch, config):
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "https://intake.example.com/x")
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", LONG_SECRET)
        monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", "2026-01-01")
        assert support_config.outbound_status() == "ok"

    def test_nothing_configured_is_info(self, config):
        assert support_config.outbound_status() == "info"

    def test_half_configured_is_a_warning(self, monkeypatch, config):
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "https://intake.example.com/x")
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", LONG_SECRET)
        assert support_config.outbound_status() == "warning"

    def test_an_unusable_value_is_a_warning_not_info(self, monkeypatch, config):
        """Set and refused is half-configured, not "mirrors nowhere"."""
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", "short")
        assert support_config.outbound_status() == "warning"

    def test_an_http_url_is_a_warning_not_ok(self, monkeypatch, config):
        """Everything set, nothing sendable - the verdict must say so."""
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "http://intake.example.com/x")
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", LONG_SECRET)
        monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", "2026-01-01")
        assert support_config.outbound_status() == "warning"

    @pytest.mark.parametrize(
        "env",
        [
            {},
            {"AGNES_SUPPORT_INTAKE_URL": "https://intake.example.com/x"},
            {"AGNES_SUPPORT_INTAKE_SECRET": "short"},
            {"AGNES_SUPPORT_CUTOVER_AT": "last tuesday"},
        ],
    )
    def test_no_configuration_ever_grades_as_error(self, monkeypatch, config, env):
        """`post-deploy-smoke-test.sh` maps an error row to a FAIL of the
        whole gate, so no support-mirror state may reach one."""
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        assert support_config.outbound_status() in ("ok", "info", "warning")


class TestTheVaultFallback:
    """env > vault, read on every call. The reason it exists: on a host that
    rewrites its env file at boot, a hand-set secret vanished at the next
    boot and turned the mirror off with it."""

    def test_the_vault_is_used_when_the_environment_is_unset(self, config, vault):
        vault["AGNES_SUPPORT_PUSH_SECRET"] = LONG_SECRET
        assert support_config.push_secret() == LONG_SECRET
        assert support_config.configured() is True
        assert support_config.secret_status("AGNES_SUPPORT_PUSH_SECRET")[0] == "vault"

    def test_the_outbound_secret_falls_back_too(self, config, vault):
        vault["AGNES_SUPPORT_INTAKE_SECRET"] = LONG_SECRET
        assert support_config.intake_secret() == LONG_SECRET

    def test_the_environment_wins_and_the_vault_is_not_consulted(self, monkeypatch, config):
        def boom(name):
            raise AssertionError("the vault must not be consulted when the environment sets the secret")

        monkeypatch.setattr(support_config, "_vault_secret", boom)
        monkeypatch.setenv("AGNES_SUPPORT_PUSH_SECRET", LONG_SECRET)
        assert support_config.push_secret() == LONG_SECRET
        assert support_config.secret_status("AGNES_SUPPORT_PUSH_SECRET")[0] == "env"

    @pytest.mark.parametrize("value", ["", "   ", "\n"])
    def test_a_blank_environment_value_falls_through_to_the_vault(self, monkeypatch, config, vault, value):
        monkeypatch.setenv("AGNES_SUPPORT_PUSH_SECRET", value)
        vault["AGNES_SUPPORT_PUSH_SECRET"] = LONG_SECRET
        assert support_config.push_secret() == LONG_SECRET

    def test_a_short_environment_value_is_not_rescued_by_the_vault(self, monkeypatch, config, vault):
        """The environment is authoritative even when it is wrong. Falling
        back would make a deployment-set variable look in control while a
        different value authenticated the instance."""
        monkeypatch.setenv("AGNES_SUPPORT_PUSH_SECRET", "too-short")
        vault["AGNES_SUPPORT_PUSH_SECRET"] = LONG_SECRET
        assert support_config.push_secret() == ""
        assert support_config.configured() is False
        assert support_config.secret_status("AGNES_SUPPORT_PUSH_SECRET")[0] == "env"

    def test_a_short_vault_value_fails_closed_and_says_where_it_came_from(self, config, vault, caplog):
        vault["AGNES_SUPPORT_PUSH_SECRET"] = "too-short"
        with caplog.at_level(logging.WARNING):
            assert support_config.push_secret() == ""
        assert "AGNES_SUPPORT_PUSH_SECRET" in caplog.text
        assert "vault" in caplog.text

    def test_a_vault_write_takes_effect_on_the_next_call(self, config, vault):
        """No cache: the brief this exists for is "no restart"."""
        assert support_config.push_secret() == ""
        vault["AGNES_SUPPORT_PUSH_SECRET"] = LONG_SECRET
        assert support_config.push_secret() == LONG_SECRET
        del vault["AGNES_SUPPORT_PUSH_SECRET"]
        assert support_config.push_secret() == ""

    def test_secret_status_reports_source_and_usability_together(self, monkeypatch, config, vault):
        monkeypatch.setenv("AGNES_SUPPORT_PUSH_SECRET", "short")
        vault["AGNES_SUPPORT_INTAKE_SECRET"] = LONG_SECRET
        assert support_config.secret_status("AGNES_SUPPORT_PUSH_SECRET") == ("env", False)
        assert support_config.secret_status("AGNES_SUPPORT_INTAKE_SECRET") == ("vault", True)

    def test_parse_cutover_is_the_resolvers_parser(self):
        """`/admin/server-config` validates with this same function, so a save
        cannot accept what `cutover_at` would drop."""
        assert support_config.parse_cutover(" 2026-10-01 ").tzinfo is not None
        with pytest.raises(ValueError):
            support_config.parse_cutover("last tuesday")

    def test_an_undecryptable_vault_row_is_an_unusable_vault_secret_not_unset(self, config, vault):
        """One rule for the admin card and the support bundle: a row that
        will not decrypt is a broken credential, never a missing one."""
        vault["AGNES_SUPPORT_PUSH_SECRET"] = UNREADABLE
        assert support_config.push_secret() == ""
        assert support_config.secret_status("AGNES_SUPPORT_PUSH_SECRET") == ("vault", False)

    def test_nothing_anywhere_is_unset(self, config):
        assert support_config.secret_status("AGNES_SUPPORT_INTAKE_SECRET")[0] == "unset"

    def test_secret_status_refuses_a_name_outside_the_allow_list(self):
        with pytest.raises(ValueError):
            support_config.secret_status("DATABASE_URL")[0]

    def test_a_vault_held_intake_secret_makes_the_outbound_side_touched(self, config, vault):
        """`outbound_is_untouched` used to read the raw environment only, so a
        vault-configured instance would have graded as mirroring nowhere."""
        vault["AGNES_SUPPORT_INTAKE_SECRET"] = LONG_SECRET
        assert support_config.outbound_is_untouched() is False
        assert support_config.outbound_status() == "warning"

    def test_an_undecryptable_intake_row_is_touched_not_untouched(self, config, vault):
        """After an AGNES_VAULT_KEY change the row reads as unset but still
        exists. That is a broken mirror, and must grade as a warning rather
        than as an instance that deliberately mirrors nowhere."""
        vault["AGNES_SUPPORT_INTAKE_SECRET"] = UNREADABLE
        assert support_config.intake_secret() == ""
        assert support_config.outbound_is_untouched() is False
        assert support_config.outbound_status() == "warning"

    def test_a_vault_configured_mirror_is_ok(self, config, vault):
        config["intake_url"] = "https://intake.example.com/x"
        config["cutover_at"] = "2026-01-01"
        vault["AGNES_SUPPORT_INTAKE_SECRET"] = LONG_SECRET
        assert support_config.outbound_gap() == []
        assert support_config.outbound_status() == "ok"
        assert support_config.outbound_can_reach_tracker() is True


class TestTheRealVaultSeam:
    """``_vault_secret`` itself, with the autouse fake put back."""

    @pytest.fixture
    def real(self, monkeypatch):
        monkeypatch.setattr(support_config, "_vault_secret", _REAL_VAULT_SECRET)

    def test_it_reads_and_strips_the_repository_value(self, monkeypatch, real):
        class _Repo:
            def get(self, name):
                return f"  {LONG_SECRET}\n" if name == "support/push_secret" else None

        monkeypatch.setattr("src.repositories.system_secrets_repo", lambda: _Repo())
        assert support_config.push_secret() == LONG_SECRET

    def test_a_failing_lookup_is_unset_not_a_crash(self, monkeypatch, real, caplog):
        """Fail closed: the receiver answers 503, the sender stays off."""

        def boom():
            raise RuntimeError("db down")

        monkeypatch.setattr("src.repositories.system_secrets_repo", boom)
        with caplog.at_level(logging.WARNING):
            assert support_config.push_secret() == ""
        assert support_config.configured() is False
        assert "treating it as unset" in caplog.text

    def test_a_failing_lookup_is_logged_once_not_per_call(self, monkeypatch, real, caplog):
        """The receiver resolves the secret before authenticating anything,
        so a per-call warning would hand log volume to any caller."""

        def boom():
            raise RuntimeError("db down")

        monkeypatch.setattr("src.repositories.system_secrets_repo", boom)
        with caplog.at_level(logging.WARNING):
            for _ in range(5):
                support_config.push_secret()
        assert caplog.text.count("vault lookup for AGNES_SUPPORT_PUSH_SECRET failed") == 1

    def test_it_refuses_a_name_outside_the_allow_list(self, real):
        with pytest.raises(ValueError):
            support_config._vault_secret("DATABASE_URL")


class TestAPinnedIntakeUrl:
    def test_a_pin_alone_is_a_touched_setting(self, monkeypatch, config):
        """URL pinned by the deployment, no secret, no cutover: part configured, not untouched."""
        monkeypatch.setattr(support_config, "pinned_intake_url", lambda: "https://pinned.example.com/x")
        assert support_config.outbound_is_untouched() is False
        assert support_config.outbound_status() == "warning"

    def test_the_pin_wins_over_the_environment_variable(self, monkeypatch, config):
        monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "https://env.example.com/x")
        monkeypatch.setattr(support_config, "pinned_intake_url", lambda: "https://pinned.example.com/x")
        assert support_config.intake_url() == "https://pinned.example.com/x"
