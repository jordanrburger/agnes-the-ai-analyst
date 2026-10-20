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


def test_digest_message_lists_items_skipped_and_unavailable():
    from src.personal_agent.messages import digest_message

    text = digest_message(
        _view([_item(1), _item(2)], [_skip(1), _skip(2)], unavailable=2),
        {"evt_1": "comment", "evt_2": "version"},
    )

    assert text.startswith("**Your artifacts · Tue 20 Oct**")
    assert text.count("\n- ") == 2
    assert "**[Doc 1](https://hub.example.com/p/1)** · comment — Changed" in text
    assert "· new version" in text
    assert "[Skip 1](https://hub.example.com/p/s1)" in text
    assert "2 updates are no longer available." in text


def test_digest_message_caps_items_and_skipped_with_accurate_counts():
    from src.personal_agent.messages import MAX_ITEMS, MAX_SKIPPED_TITLES, digest_message

    text = digest_message(_view([_item(n) for n in range(12)], [_skip(n) for n in range(7)]), {})

    assert text.count("\n- ") == MAX_ITEMS
    assert "12 updates worth a look" in text
    assert "and 4 more — ask me to show them" in text
    assert text.count("[Skip ") == MAX_SKIPPED_TITLES
    assert "I left out 7 smaller updates" in text
    assert text.split("I left out")[1].count("and 4 more") == 1


def test_digest_message_skipped_only_and_unavailable_only():
    from src.personal_agent.messages import digest_message

    skipped_only = digest_message(_view(skipped=[_skip(1)]), {})
    unavailable_only = digest_message(_view(unavailable=3), {})

    assert "worth a look" not in skipped_only
    assert "[Skip 1](" in skipped_only
    assert "no longer available" not in skipped_only
    assert "[" not in unavailable_only.split("\n\n", 1)[1]
    assert "3 updates from yesterday are no longer available." in unavailable_only
    assert digest_message(_view(), {}) is None


def test_digest_message_without_event_kind_falls_back_to_a_neutral_word():
    from src.personal_agent.messages import digest_message

    text = digest_message(_view([_item(1)]), {})

    assert "· update — Changed" in text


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


def test_share_and_mention_messages_carry_the_structured_parts():
    from src.personal_agent.messages import mention_message, share_message

    share = share_message("Evgeniia", "Pricing", "https://hub.example.com/p/1", "commenter", "A new table. More later.")
    mention = mention_message("Ana", "Pricing", "https://hub.example.com/p/1#rv-thread-7", "Please confirm Q3")

    assert share.startswith("**Evgeniia** shared **[Pricing](https://hub.example.com/p/1)** with you")
    assert "Commenter" in share
    assert share.endswith("A new table.")
    assert "[Pricing](https://hub.example.com/p/1#rv-thread-7)" in mention
    assert "“Please confirm Q3”" in mention
