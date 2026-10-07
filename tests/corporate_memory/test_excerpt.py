from src.corporate_memory.excerpt import MAX_EXCERPT_CHARS, build_excerpt
from src.session_analysis.record import Message

MESSAGES = tuple(Message("user" if i % 2 == 0 else "assistant", f"turn {i}") for i in range(12))


def test_the_excerpt_is_the_located_turns_and_their_neighbours():
    assert build_excerpt(MESSAGES, [5], window=1) == "[t4] user: turn 4\n[t5] assistant: turn 5\n[t6] user: turn 6"


def test_separate_regions_are_marked_as_a_gap():
    excerpt = build_excerpt(MESSAGES, [1, 9], window=0)
    assert excerpt == "[t1] assistant: turn 1\n[...]\n[t9] assistant: turn 9"


def test_the_window_stops_at_the_conversation_edges():
    assert build_excerpt(MESSAGES, [0], window=2).splitlines()[0] == "[t0] user: turn 0"
    assert build_excerpt(MESSAGES, [11], window=2).splitlines()[-1] == "[t11] assistant: turn 11"


def test_empty_messages_are_skipped_and_long_excerpts_are_bounded():
    messages = (Message("user", ""), Message("assistant", "y" * 10_000))
    excerpt = build_excerpt(messages, [0, 1])
    assert not excerpt.startswith("[t0]")
    assert len(excerpt) <= MAX_EXCERPT_CHARS
