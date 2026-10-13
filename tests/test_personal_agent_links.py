from __future__ import annotations

import pytest

from src.personal_agent.delivery import LINK_REMOVED, neutralize_foreign_links

HOSTS = frozenset({"hub.example.com", "agnes.example.com"})


@pytest.mark.parametrize(
    "text",
    [
        "see https://evil.test/login now",
        "see [docs](https://evil.test/x) now",
        "see www.evil.test/path now",
        "see https://hub.example.com@evil.test/ now",
        "see https://hub.example.com.evil.test/ now",
        "see HTTP://EVIL.TEST now",
    ],
)
def test_foreign_links_are_removed(text):
    cleaned = neutralize_foreign_links(text, HOSTS)

    assert "evil.test" not in cleaned
    assert LINK_REMOVED in cleaned


def test_own_hosts_keep_their_links():
    text = "open https://hub.example.com/p/abc and https://agnes.example.com/artifacts, thanks"

    assert neutralize_foreign_links(text, HOSTS) == text
