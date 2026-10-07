from __future__ import annotations

from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import pytest

from app.services import issue_file_links as links

NOW = datetime(2026, 10, 7, 12, 30, 15, tzinfo=UTC)


@pytest.fixture
def https_instance(monkeypatch):
    monkeypatch.setattr("app.instance_config.get_public_url", lambda: "https://agnes.example.com/")


def _parts(url: str) -> tuple[str, str, str, str]:
    issue_id, upload_id, expires, signature = urlsplit(url).path.removeprefix(links.LINK_PATH_PREFIX + "/").split("/")
    return issue_id, upload_id, expires, signature


class TestMinting:
    def test_the_link_is_absolute_under_the_public_url_and_expires_in_30_days(self, https_instance):
        link = links.mint("iss_abc", "u1", now=NOW)
        assert link is not None
        assert link.url.startswith("https://agnes.example.com/api/issue-file-links/iss_abc/u1/")
        assert link.expires_at == NOW.replace(microsecond=0) + timedelta(days=30)
        assert _parts(link.url)[2] == str(int(link.expires_at.timestamp()))

    @pytest.mark.parametrize(
        "base",
        [
            "",
            "http://agnes.example.com",
            "agnes.example.com",
            "https://",
            "https://agnes.example.com@evil.example",
            "https://user:pass@agnes.example.com",
        ],
    )
    def test_no_link_without_an_https_public_url(self, monkeypatch, base):
        monkeypatch.setattr("app.instance_config.get_public_url", lambda: base)
        assert links.mint("iss_abc", "u1", now=NOW) is None
        assert links.links_available() is False

    def test_a_failing_config_read_means_no_link(self, monkeypatch):
        def _boom():
            raise RuntimeError("config unreadable")

        monkeypatch.setattr("app.instance_config.get_public_url", _boom)
        assert links.mint("iss_abc", "u1", now=NOW) is None


class TestVerifying:
    def test_a_minted_link_verifies_until_it_expires(self, https_instance):
        link = links.mint("iss_abc", "u1", now=NOW)
        issue_id, upload_id, expires, signature = _parts(link.url)
        assert links.verify(issue_id, upload_id, expires, signature, now=NOW + timedelta(days=29, hours=23))
        assert not links.verify(issue_id, upload_id, expires, signature, now=NOW + timedelta(days=30))

    def test_a_tampered_signature_fails(self, https_instance):
        _, _, expires, signature = _parts(links.mint("iss_abc", "u1", now=NOW).url)
        flipped = ("0" if signature[0] != "0" else "1") + signature[1:]
        assert not links.verify("iss_abc", "u1", expires, flipped, now=NOW)

    def test_a_pushed_out_expiry_fails(self, https_instance):
        _, _, expires, signature = _parts(links.mint("iss_abc", "u1", now=NOW).url)
        assert not links.verify("iss_abc", "u1", str(int(expires) + 86400), signature, now=NOW)

    def test_another_uploads_token_fails(self, https_instance):
        _, _, expires, signature = _parts(links.mint("iss_abc", "u1", now=NOW).url)
        assert not links.verify("iss_abc", "u2", expires, signature, now=NOW)
        assert not links.verify("iss_other", "u1", expires, signature, now=NOW)

    @pytest.mark.parametrize(
        ("expires", "signature"),
        [("abc", "0" * 64), ("1", "0" * 63), ("1", "G" * 64), ("-1", "0" * 64), ("", ""), ("1" * 13, "0" * 64)],
    )
    def test_malformed_parts_fail_without_raising(self, expires, signature):
        assert links.verify("iss_abc", "u1", expires, signature, now=NOW) is False

    def test_the_key_is_not_the_signing_secret_itself(self):
        import hashlib
        import hmac

        from app.auth.jwt import get_signing_secret

        message = b"\x00".join([b"iss_abc", b"u1", b"100"])
        raw = hmac.new(get_signing_secret().encode(), message, hashlib.sha256).hexdigest()
        assert links.sign("iss_abc", "u1", 100) != raw


class TestTheLine:
    def test_the_line_names_the_file_its_size_and_the_expiry_date(self):
        link = links.FileLink(url="https://agnes.example.com/x", expires_at=datetime(2026, 11, 6, 12, 0, tzinfo=UTC))
        assert (
            links.link_line("capture.mp4", 12_345_678, link)
            == "[capture.mp4 (12.3 MB, link valid until 2026-11-06)](https://agnes.example.com/x)"
        )

    def test_brackets_and_whitespace_in_a_name_cannot_break_the_link(self):
        link = links.FileLink(url="https://agnes.example.com/x", expires_at=NOW)
        line = links.link_line("log [final]\n v2].txt", 4_000_000, link)
        assert line == "[log (final) v2).txt (4 MB, link valid until 2026-10-07)](https://agnes.example.com/x)"

    @pytest.mark.parametrize(("size", "shown"), [(3_500_001, "3.5"), (50_000_000, "50"), (12_960_000, "13")])
    def test_sizes_read_in_decimal_megabytes(self, size, shown):
        assert links.size_in_mb(size) == shown
