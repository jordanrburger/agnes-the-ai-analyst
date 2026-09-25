"""#2664: the shared URL-safety mechanics and the four named policies.

Every case here is pinned to a documented pre-existing behavior of one of
the five call sites this module replaces (see ``src/url_safety.py``'s
module docstring), or to the two pitfalls the consolidation exists to
close (control-character scheme probing, backslash protocol-relative).
Regression tests for each migrated call site live beside that call site;
this file is about the shared mechanics themselves.
"""

from __future__ import annotations

import pytest

from src.url_safety import (
    EXTERNAL_HTTP,
    PAGE_LINK,
    SAME_ORIGIN,
    SOURCE_CITATION,
    UrlReason,
    classify,
)
from tests.helpers.unsafe_urls import UNSAFE_DESTINATIONS


class TestEmptyAndTypes:
    @pytest.mark.parametrize("value", [None, "", "   ", 123, 1.5, [], {}])
    def test_empty_or_non_string_is_empty(self, value):
        assert classify(value, EXTERNAL_HTTP).reason is UrlReason.EMPTY

    def test_empty_value_is_none(self):
        assert classify(None, EXTERNAL_HTTP).value is None


class TestSharedAttackCorpus:
    """Every destination in the shared corpus must be refused by every
    policy that accepts an absolute URL or a bare relative path — the
    corpus is scheme attacks (which EXTERNAL_HTTP/PAGE_LINK/SOURCE_CITATION
    all judge) plus protocol-relative attacks (which PAGE_LINK and
    SAME_ORIGIN, the two relative-accepting policies, must also judge)."""

    @pytest.mark.parametrize("destination", UNSAFE_DESTINATIONS)
    def test_external_http_refuses(self, destination):
        assert not classify(destination, EXTERNAL_HTTP).ok

    @pytest.mark.parametrize("destination", UNSAFE_DESTINATIONS)
    def test_page_link_refuses(self, destination):
        assert not classify(destination, PAGE_LINK).ok

    @pytest.mark.parametrize(
        "destination",
        [d for d in UNSAFE_DESTINATIONS if d.startswith(("/", "\\"))],
    )
    def test_same_origin_refuses_protocol_relative_spellings(self, destination):
        assert not classify(destination, SAME_ORIGIN).ok

    @pytest.mark.parametrize("destination", UNSAFE_DESTINATIONS)
    def test_source_citation_refuses(self, destination):
        assert not classify(destination, SOURCE_CITATION).ok


class TestControlCharacterProbe:
    """java\\tscript: and friends must never validate as their scheme."""

    @pytest.mark.parametrize(
        "value",
        [
            "java\tscript:alert(1)",
            "java\nscript:alert(1)",
            "java\rscript:alert(1)",
            "  javascript:alert(1)",
            "javascript\x00:alert(1)",
            "﻿javascript:alert(1)",
        ],
    )
    def test_refused_for_every_absolute_capable_policy(self, value):
        assert not classify(value, EXTERNAL_HTTP).ok
        assert not classify(value, PAGE_LINK).ok
        assert not classify(value, SOURCE_CITATION).ok

    def test_noise_does_not_launder_an_allowed_scheme_either(self):
        # Sanity check the probe cuts both ways: noise around an allowed
        # scheme still resolves to that scheme, not to "no scheme detected".
        result = classify("  https://example.com/x", EXTERNAL_HTTP)
        assert result.ok


class TestBackslashProtocolRelative:
    @pytest.mark.parametrize(
        "value",
        ["//evil.example.com/x", "/\\evil.example.com/x", "\\\\evil.example.com/x", "\\/evil.example.com/x"],
    )
    def test_page_link_refuses_every_spelling(self, value):
        assert classify(value, PAGE_LINK).reason is UrlReason.PROTOCOL_RELATIVE

    @pytest.mark.parametrize(
        "value",
        ["//evil.example.com/x", "/\\evil.example.com/x", "\\\\evil.example.com/x", "\\/evil.example.com/x"],
    )
    def test_same_origin_refuses_every_spelling(self, value):
        # \\evil and \/evil don't start with a literal "/", so they are
        # NOT_RELATIVE rather than PROTOCOL_RELATIVE — either way, refused.
        result = classify(value, SAME_ORIGIN)
        assert not result.ok


class TestExternalHttp:
    def test_accepts_http_and_https_with_host(self):
        assert classify("http://example.com/x", EXTERNAL_HTTP).ok
        assert classify("https://example.com/x", EXTERNAL_HTTP).ok

    def test_refuses_ftp(self):
        assert classify("ftp://example.com/x", EXTERNAL_HTTP).reason is UrlReason.BAD_SCHEME

    def test_refuses_relative_path(self):
        assert classify("/dashboard", EXTERNAL_HTTP).reason is UrlReason.BAD_SCHEME

    @pytest.mark.parametrize(
        "value",
        [
            "https://@/x",
            "https://:443/x",
            "https://user:pw@/x",
            "https:///x",
        ],
    )
    def test_refuses_authority_with_no_real_host(self, value):
        # #2549: netloc is truthy for these (userinfo/port with no host);
        # hostname correctly reads them as None. EXTERNAL_HTTP must use
        # the hostname check, matching the fixed implementation.
        assert classify(value, EXTERNAL_HTTP).reason is UrlReason.NO_HOST

    def test_bad_port_is_unparseable(self):
        assert classify("https://example.com:notaport/x", EXTERNAL_HTTP).reason is UrlReason.UNPARSEABLE

    def test_internal_space_in_scheme_is_refused_not_laundered(self):
        """#2775 review (Devin): noise-stripping the probe for scheme
        detection must not manufacture a valid scheme+host out of a value
        that no browser would actually resolve that way. "https ://x" has
        no real scheme (the space breaks it) -- refusing it here matches
        the pre-migration behavior (raw urlparse, no stripping at all) and
        avoids storing a value that silently fails to link."""
        result = classify("https ://example.com", EXTERNAL_HTTP)
        assert not result.ok
        assert result.value == "https ://example.com"  # unmangled, for the caller to report back

    def test_respects_caller_supplied_max_length(self):
        long_url = "https://example.com/" + "a" * 3000
        assert classify(long_url, EXTERNAL_HTTP, max_length=2048).reason is UrlReason.TOO_LONG
        assert classify(long_url, EXTERNAL_HTTP).ok  # no cap given -> not enforced


class TestPageLink:
    def test_accepts_http_https_mailto(self):
        assert classify("https://example.com/x", PAGE_LINK).ok
        assert classify("http://example.com/x", PAGE_LINK).ok
        assert classify("mailto:someone@example.com", PAGE_LINK).ok

    def test_accepts_bare_relative_path(self):
        assert classify("/catalog/123", PAGE_LINK).ok

    def test_accepts_fragment_and_query(self):
        assert classify("#section", PAGE_LINK).ok
        assert classify("?x=1", PAGE_LINK).ok

    def test_does_not_require_host_on_absolute_url(self):
        # Matches the pre-existing _page_url behavior exactly: it never
        # checked for a host on an allowed scheme.
        assert classify("https:///no-host", PAGE_LINK).ok

    def test_refuses_javascript(self):
        assert classify("javascript:alert(1)", PAGE_LINK).reason is UrlReason.BAD_SCHEME


class TestSourceCitation:
    @pytest.mark.parametrize(
        "value,expected_reason",
        [
            ("javascript:alert(1)", UrlReason.BAD_SCHEME),
            ("data:text/html,<script>alert(1)</script>", UrlReason.BAD_SCHEME),
            ("http://contoso.sharepoint.com/deal.docx", UrlReason.BAD_SCHEME),
            ("https:///deal.docx", UrlReason.NO_HOST),
        ],
    )
    def test_matches_facts_pg_reason_table(self, value, expected_reason):
        assert classify(value, SOURCE_CITATION).reason is expected_reason

    def test_over_length_cap(self):
        long_url = "https://" + "a" * 3000 + ".example.com"
        assert classify(long_url, SOURCE_CITATION, max_length=2048).reason is UrlReason.TOO_LONG

    def test_accepts_valid_https(self):
        assert classify("https://contoso.sharepoint.com/deal.docx", SOURCE_CITATION).ok

    def test_does_not_validate_port(self):
        """#2775 review (Devin): the pre-migration `_validate_source_url`
        never read `.port` (only EXTERNAL_HTTP's `external_url.py` did) --
        SOURCE_CITATION must not newly start rejecting a malformed port an
        ingest producer sent, or citation links silently disappear from
        affected ingests beyond what this migration set out to change."""
        assert classify("https://example.com:notaport/x", SOURCE_CITATION).ok


class TestSameOrigin:
    def test_accepts_plain_path(self):
        assert classify("/dashboard", SAME_ORIGIN).ok
        assert classify("/catalog?bar=baz", SAME_ORIGIN).ok

    def test_refuses_double_slash(self):
        assert classify("//evil/", SAME_ORIGIN).reason is UrlReason.PROTOCOL_RELATIVE

    def test_refuses_no_leading_slash(self):
        assert classify("dashboard", SAME_ORIGIN).reason is UrlReason.NOT_RELATIVE
        assert classify("javascript:alert(1)", SAME_ORIGIN).reason is UrlReason.NOT_RELATIVE
        assert classify("http://evil/", SAME_ORIGIN).reason is UrlReason.NOT_RELATIVE

    def test_does_not_strip_the_candidate(self):
        # safe_next_path never .strip()s — a leading-space candidate must
        # NOT be treated as if it started with "/".
        assert classify(" /dashboard", SAME_ORIGIN).reason is UrlReason.NOT_RELATIVE

    @pytest.mark.parametrize(
        "value", ["/\t/evil.example", "/\t\t/evil.example", "/\r/evil.example", "/\n/evil.example"]
    )
    def test_refuses_a_tab_disguised_double_slash(self, value):
        """#2775 review (Devin): a browser discards TAB/CR/LF ANYWHERE in a
        URL before further parsing (WHATWG), so "/\\t/evil.example" resolves
        to "//evil.example" -- leaving the origin -- even though it does not
        literally start with "//". The literal-only check let this through;
        judging on the browser's view (not the raw candidate) closes it."""
        assert classify(value, SAME_ORIGIN).reason is UrlReason.PROTOCOL_RELATIVE

    def test_does_not_falsely_flag_a_tab_that_leaves_a_single_slash(self):
        # A tab that does NOT create a second slash is still a same-origin
        # path once the browser drops it -- must not become a false refusal.
        assert classify("/foo\tbar", SAME_ORIGIN).ok
