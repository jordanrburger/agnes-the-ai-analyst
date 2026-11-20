"""Account email templates + multipart transport (invites / reset / magic link / guest / doctor).

Pins the redesign of the three auth emails: branded subject with the instance
name, HTML part with a CTA button and link validity, plaintext part carrying
the same copy, instance-named ``From:`` display name — replacing the bare
one-line plaintext ("Click to set up your password: <url>") that commonly
tripped spam filters.
"""

from datetime import UTC, datetime, timedelta
from email.utils import parseaddr

import pytest

from app.auth.email_templates import (
    artifact_guest_invite_email,
    doctor_test_email,
    human_ttl,
    invite_email,
    magic_link_email,
    reset_email,
    sign_in_invite_email,
)

LINK = "https://analyst.example.com/auth/password/setup?email=jan%40example.com&token=abc123"


@pytest.fixture
def named_instance(monkeypatch):
    monkeypatch.setattr("app.instance_config.get_instance_name", lambda: "Acme Analyst")


class TestHumanTtl:
    def test_days(self):
        assert human_ttl(timedelta(days=7)) == "7 days"

    def test_single_day_reads_as_hours(self):
        assert human_ttl(timedelta(days=1)) == "24 hours"

    def test_single_hour(self):
        assert human_ttl(timedelta(seconds=3600)) == "1 hour"

    def test_minutes(self):
        assert human_ttl(timedelta(minutes=15)) == "15 minutes"

    def test_mixed_falls_through_to_minutes(self):
        assert human_ttl(timedelta(hours=1, minutes=30)) == "90 minutes"


class TestTemplateCopy:
    """Each flow: subject names the instance, both parts carry link + validity."""

    def test_invite_names_the_inviter(self, named_instance):
        subject, text, html_body = invite_email("jan@example.com", LINK, timedelta(days=7), inviter="Petra Novak")
        assert subject == "Petra Novak invited you to Acme Analyst"
        for part in (text, html_body):
            assert LINK in part or LINK.replace("&", "&amp;") in part
            assert "7 days" in part
            assert "Set a password" in part
        assert "jan@example.com" in text
        assert "analyst.example.com" in text
        assert "No account is active until a password is set" in text

    def test_invite_without_inviter_keeps_generic_subject(self, named_instance):
        subject, text, _ = invite_email("jan@example.com", LINK, timedelta(days=7))
        assert subject == "You've been invited to Acme Analyst"
        assert "An administrator invited jan@example.com" in text

    def test_self_requested_setup_link_does_not_claim_an_admin(self, named_instance):
        subject, text, _ = invite_email("jan@example.com", LINK, timedelta(days=7), self_requested=True)
        assert subject == "Set up your Acme Analyst account"
        assert "You asked for a link" in text
        assert "administrator" not in text.lower()

    def test_reset(self, named_instance):
        subject, text, html_body = reset_email("jan@example.com", LINK, timedelta(hours=24))
        assert subject == "Reset your Acme Analyst password"
        assert "Choose a new password" in text
        assert "Choose a new password" in html_body
        assert "24 hours" in text
        assert "Your password stays the same" in text

    def test_admin_reset_names_the_admin(self, named_instance):
        subject, text, _ = reset_email("jan@example.com", LINK, timedelta(hours=24), reset_by="Petra Novak")
        assert subject == "Choose a new Acme Analyst password"
        assert "Petra Novak reset the password for jan@example.com" in text
        assert "If it wasn't you" not in text

    def test_magic_link(self, named_instance):
        subject, text, html_body = magic_link_email("jan@example.com", LINK, timedelta(seconds=3600))
        assert subject == "Sign in to Acme Analyst"
        assert "Sign in" in html_body
        assert "1 hour" in text

    def test_html_is_self_contained(self, named_instance):
        """No images and no external fetches — nothing for a client to block."""
        _, _, html_body = invite_email("jan@example.com", LINK, timedelta(days=7))
        assert "<img" not in html_body
        assert "http" not in html_body.replace(LINK.replace("&", "&amp;"), "")

    def test_doctor_test_email_uses_the_shared_layout(self, named_instance):
        subject, text, html_body = doctor_test_email()
        assert subject == "Test email from Acme Analyst"
        assert "Outgoing email works on Acme Analyst" in text
        assert 'class="x-card"' in html_body

    def test_guest_invite_avoids_internal_jargon(self, named_instance):
        subject, text, html_body = artifact_guest_invite_email(
            inviter="Petra Novak",
            title="Q4 pipeline review",
            link="https://reports.example.com/p/abc/guest",
            expires_at=datetime(2026, 12, 9, 14, 0, tzinfo=UTC),
            can_comment=True,
        )
        assert subject == "Petra Novak shared “Q4 pipeline review” with you"
        assert "Wed 9 Dec 2026, 14:00 UTC" in text
        assert "Read and comment" in text
        assert "artifact" not in (text + html_body).lower()


class TestConnectStep:
    """With the connect_page switch on, invites say the next step is connecting an AI tool."""

    @pytest.fixture
    def connect_on(self, named_instance, monkeypatch):
        monkeypatch.setattr("app.instance_config.get_connect_page_enabled", lambda: True)
        monkeypatch.setattr("app.instance_config.get_instance_brand", lambda: "Foundry AI")

    @pytest.fixture
    def connect_off(self, named_instance, monkeypatch):
        monkeypatch.setattr("app.instance_config.get_connect_page_enabled", lambda: False)

    def test_password_invite_mentions_connecting_when_on(self, connect_on):
        _, text, html_body = invite_email("jan@example.com", LINK, timedelta(days=7), inviter="Petra Novak")
        for part in (text, html_body):
            assert "Connect Foundry AI to Claude or another AI tool you use" in part

    def test_sign_in_invite_mentions_connecting_when_on(self, connect_on):
        subject, text, html_body = sign_in_invite_email(
            "jan@example.com", "https://analyst.example.com/login", "Google", inviter="Petra Novak"
        )
        assert subject == "Petra Novak invited you to Acme Analyst"
        assert "Sign in with Google" in html_body
        assert "Connect Foundry AI to Claude or another AI tool you use" in text

    def test_invites_stay_quiet_about_connecting_when_off(self, connect_off):
        _, setup_text, _ = invite_email("jan@example.com", LINK, timedelta(days=7))
        _, sign_in_text, _ = sign_in_invite_email("jan@example.com", "https://analyst.example.com/login", None)
        assert "AI tool" not in setup_text
        assert "AI tool" not in sign_in_text


class TestHtmlEscaping:
    """Operator config and caller-supplied text are data, not markup."""

    def test_instance_name_is_escaped(self, monkeypatch):
        monkeypatch.setattr(
            "app.instance_config.get_instance_name",
            lambda: 'Acme <script>alert("x")</script> & Co',
        )
        _, _, html_body = invite_email("jan@example.com", LINK, timedelta(days=7))
        assert "<script>" not in html_body
        assert "&lt;script&gt;" in html_body

    def test_email_address_is_escaped(self, named_instance):
        _, _, html_body = invite_email('"<b>x</b>"@example.com', LINK, timedelta(days=7))
        assert "<b>x</b>" not in html_body

    def test_link_is_attribute_escaped(self, named_instance):
        _, _, html_body = invite_email("jan@example.com", 'https://h.example/?a=1&b="2"', timedelta(days=7))
        assert 'href="https://h.example/?a=1&amp;b=&quot;2&quot;"' in html_body


class TestMultipartTransport:
    """send_smtp_email with body_html → multipart/alternative, named sender."""

    def _capture(self, monkeypatch, **kwargs):
        from app.auth._common import send_smtp_email

        sent: list = []

        class FakeSMTP:
            def __init__(self, host, port):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def starttls(self):
                pass

            def login(self, user, password):
                pass

            def send_message(self, msg):
                sent.append(msg)

        monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
        monkeypatch.setattr("smtplib.SMTP", FakeSMTP)
        send_smtp_email("to@example.com", "Subject", "plain text", **kwargs)
        assert len(sent) == 1
        return sent[0]

    def test_html_body_builds_multipart_alternative(self, monkeypatch):
        msg = self._capture(monkeypatch, body_html="<p>hi</p>")
        assert msg.get_content_type() == "multipart/alternative"
        parts = list(msg.iter_parts())
        # Plaintext first, HTML last — clients render the last part they support.
        assert [p.get_content_type() for p in parts] == ["text/plain", "text/html"]
        assert "plain text" in parts[0].get_content()
        assert "<p>hi</p>" in parts[1].get_content()

    def test_without_html_stays_plaintext(self, monkeypatch):
        msg = self._capture(monkeypatch)
        assert msg.get_content_type() == "text/plain"
        assert "plain text" in msg.get_content()

    def test_from_carries_instance_display_name(self, monkeypatch):
        monkeypatch.setenv("SMTP_FROM", "noreply@example.com")
        monkeypatch.setattr("app.instance_config.get_instance_name", lambda: "Acme Analyst")
        msg = self._capture(monkeypatch)
        name, addr = parseaddr(str(msg["From"]))
        assert addr == "noreply@example.com"
        assert name == "Acme Analyst"


class TestComposeEmail:
    """The notification blocks render in both parts, escaped, with one or two buttons."""

    def test_blocks_badge_and_two_buttons(self, named_instance):
        from app.auth.email_templates import Card, Code, Notice, Quote, compose_email

        text, html_body = compose_email(
            preheader="p",
            heading="Heading <x>",
            blocks=[
                Card(title="Q4 <plan>", kind="Artifact", snippet="Summary", meta="You can edit it"),
                Quote("Petra Novak", "Can you take <this> over?"),
                Code("482913"),
                Notice("You're still the owner.", "warn"),
            ],
            cta=("Accept", "https://analyst.example.com/a"),
            secondary=("Decline", "https://analyst.example.com/b"),
            badge=("Expires Sat 21 Nov 2026", "warn"),
            why="Why.",
        )
        for part in ("Expires Sat 21 Nov 2026", "Q4 <plan>", "Petra Novak:\nCan you take <this> over?", "482913"):
            assert part in text
        assert "Decline:\nhttps://analyst.example.com/b" in text
        assert "<plan>" not in html_body and "&lt;plan&gt;" in html_body and "&lt;this&gt;" in html_body
        assert ">Accept</a>" in html_body and ">Decline</a>" in html_body
        assert "Petra Novak wrote" in html_body
        assert "is the AI analyst at Acme Analyst · analyst.example.com" in text

    def test_days_phrase_and_human_day(self):
        from app.auth.email_templates import days_phrase, human_day

        assert [days_phrase(n) for n in (-1, 0, 1, 3)] == ["today", "today", "tomorrow", "in 3 days"]
        assert human_day(datetime(2026, 11, 21, tzinfo=UTC)) == "Sat 21 Nov 2026"


class TestInstanceBranding:
    """The header band uses the instance's own colour and names its AI analyst."""

    def test_band_uses_the_instance_primary_colour_and_brand(self, named_instance, monkeypatch):
        monkeypatch.setattr("app.instance_config.get_theme_css_overrides", lambda: {"--ds-primary": "#0F766E"})
        monkeypatch.setattr("app.instance_config.get_instance_brand", lambda: "Foundry AI")
        _, text, html_body = magic_link_email("jan@example.com", LINK, timedelta(hours=1))
        assert "background-color:#0f766e" in html_body
        assert ">Foundry AI</div>" in html_body and ">Acme Analyst</div>" in html_body
        assert "Foundry AI is the AI analyst at Acme Analyst" in text

    def test_pale_colour_switches_to_dark_text(self, named_instance, monkeypatch):
        monkeypatch.setattr("app.instance_config.get_theme_css_overrides", lambda: {"--ds-primary": "#ffd34d"})
        _, _, html_body = magic_link_email("jan@example.com", LINK, timedelta(hours=1))
        assert "color:#ffffff;font-family" not in html_body
        assert "padding:12px 22px;color:#14151f;" in html_body

    def test_unusable_colour_falls_back_to_the_default(self, named_instance, monkeypatch):
        monkeypatch.setattr("app.instance_config.get_theme_css_overrides", lambda: {"--ds-primary": "var(--x)"})
        _, _, html_body = magic_link_email("jan@example.com", LINK, timedelta(hours=1))
        assert "background-color:#4338ca" in html_body
