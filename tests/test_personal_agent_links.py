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


@pytest.mark.parametrize(
    "text",
    [
        "open https://hub.example.com/p/abc and https://agnes.example.com/artifacts, thanks",
        "See https://hub.example.com:443, then reply",
    ],
)
def test_own_hosts_keep_their_links(text):
    assert neutralize_foreign_links(text, HOSTS) == text


def test_own_host_on_another_port_is_removed():
    cleaned = neutralize_foreign_links("see https://hub.example.com:8443/admin now", HOSTS)

    assert ":8443" not in cleaned
    assert LINK_REMOVED in cleaned


def _view(items=(), skipped=(), unavailable=0):
    return {
        "local_date": "2026-10-20",
        "items": list(items),
        "skipped": list(skipped),
        "unavailable_count": unavailable,
    }


def _item(n, title=None, summary="Changed"):
    return {
        "event_id": f"evt_{n}",
        "artifact_title": title or f"Doc {n}",
        "artifact_url": f"https://hub.example.com/p/{n}",
        "summary": summary,
    }


def _skip(n):
    return {"kind": "share", "artifact_title": f"Skip {n}", "artifact_url": f"https://hub.example.com/p/s{n}"}


def _links(text):
    import re

    return re.findall(r"\]\((https?://[^)]*)\)", text)


def test_digest_caps_items_and_skipped_titles_and_links_only_to_its_artifacts():
    from src.personal_agent.messages import MAX_ITEMS, MAX_SKIPPED_TITLES, digest_message

    text = digest_message(_view([_item(n) for n in range(12)], [_skip(n) for n in range(7)], unavailable=2), {})

    assert text.count("\n- ") == MAX_ITEMS
    assert text.count("[Skip ") == MAX_SKIPPED_TITLES
    assert all(link.startswith("https://hub.example.com/p/") for link in _links(text))


def test_digest_is_none_when_there_is_nothing_to_tell():
    from src.personal_agent.messages import digest_message

    assert digest_message(_view(), {}) is None


def test_hostile_text_is_literal_and_links_stay_on_the_given_hosts():
    from src.personal_agent.messages import digest_message, mention_message, share_message

    hostile = "![x](//evil.example/t) **bold** [a](javascript:alert(1)) <b>x</b>\n- injected"
    digest = digest_message(
        _view([_item(1, title=hostile, summary=hostile)], [dict(_skip(1), artifact_title=hostile)]), {}
    )
    share = share_message(hostile, hostile, "https://hub.example.com/p/9", "commenter", hostile)
    mention = mention_message(hostile, hostile, "https://hub.example.com/p/9#rv-thread-1", hostile)

    for text in (digest, share, mention):
        cleaned = neutralize_foreign_links(text, HOSTS)
        assert all(link.startswith("https://hub.example.com/") for link in _links(cleaned))
        assert "](//evil" not in cleaned
        assert "](javascript" not in cleaned
        assert "**bold**" not in cleaned
        assert "<b>" not in cleaned
        assert "\n- injected" not in cleaned
