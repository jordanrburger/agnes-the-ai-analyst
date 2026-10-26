from __future__ import annotations

from src.chat_channels.mentions import resolve_person_mentions

MEMBERS = [
    {"user_id": "u1", "email": "Ana@one.example"},
    {"user_id": "u2", "email": "ana@two.example"},
    {"user_id": "u3", "email": "bob@one.example"},
    {"user_id": "u4", "email": "analyst@one.example"},
    {"user_id": "u5", "email": "O'Brien@one.example"},
]


def resolve(text: str, author: str = "u3", slug: str | None = "analyst") -> list[str]:
    return resolve_person_mentions(text, MEMBERS, author_user_id=author, agent_slug=slug)


def test_a_shared_local_part_needs_the_full_email_and_the_agent_handle_is_never_a_person():
    assert resolve("@ana hello") == []
    assert resolve("hi @ana@one.example, and @ANA@two.example.") == ["u1", "u2"]
    assert resolve("@analyst help") == []
    assert resolve("@analyst@one.example help") == ["u4"]


def test_only_other_members_at_a_word_start_are_mentioned():
    assert resolve("@bob is me", author="u3") == []
    assert resolve("mail me at x@bob and foo@analyst@one.example") == []
    assert resolve("@nobody and @bob.", author="u1") == ["u3"]
    assert resolve("@o'brien and @bob's", author="u1") == ["u5"]
    assert resolve("@bob@invalid and @bob.x and @bob-y and @bob+z", author="u1") == []
