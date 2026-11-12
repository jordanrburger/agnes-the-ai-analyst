from src.session_analysis.signals import (
    MAX_KNOWLEDGE_SIGNALS,
    MAX_SUBJECT_CHARS,
    KnowledgeSignalRef,
    parse_knowledge_signals,
)


def test_a_well_formed_signal_is_kept():
    parsed = parse_knowledge_signals(
        [{"kind": "user_taught", "subject": "definition of active customer", "turn_ids": [3, 1]}],
        message_count=6,
    )
    assert parsed == (KnowledgeSignalRef("user_taught", "definition of active customer", (1, 3)),)


def test_turn_ids_outside_the_conversation_are_dropped():
    parsed = parse_knowledge_signals(
        [{"kind": "user_corrected", "subject": "fiscal year start", "turn_ids": [-1, 2, 9, True, "4"]}],
        message_count=6,
    )
    assert parsed == (KnowledgeSignalRef("user_corrected", "fiscal year start", (2,)),)


def test_a_signal_with_no_valid_turn_is_dropped():
    assert parse_knowledge_signals([{"kind": "user_taught", "subject": "x", "turn_ids": [42]}], message_count=6) == ()


def test_unknown_kinds_blank_subjects_and_junk_entries_are_dropped():
    parsed = parse_knowledge_signals(
        [
            {"kind": "gossip", "subject": "s", "turn_ids": [0]},
            {"kind": "user_taught", "subject": "   ", "turn_ids": [0]},
            "not a dict",
            None,
        ],
        message_count=3,
    )
    assert parsed == ()


def test_a_non_list_value_yields_nothing():
    assert parse_knowledge_signals(None, message_count=3) == ()
    assert parse_knowledge_signals({"kind": "user_taught"}, message_count=3) == ()


def test_duplicates_collapse_and_the_list_is_capped():
    raw = [{"kind": "user_taught", "subject": "Same Thing", "turn_ids": [0]}] * 2 + [
        {"kind": "user_taught", "subject": f"lesson {i}", "turn_ids": [0]} for i in range(10)
    ]
    parsed = parse_knowledge_signals(raw, message_count=2)
    assert len(parsed) == MAX_KNOWLEDGE_SIGNALS
    assert [p.subject for p in parsed].count("Same Thing") == 1


def test_long_subjects_are_truncated():
    parsed = parse_knowledge_signals([{"kind": "user_taught", "subject": "s" * 500, "turn_ids": [0]}], message_count=1)
    assert len(parsed[0].subject) == MAX_SUBJECT_CHARS


def test_to_dict_is_json_shaped():
    ref = KnowledgeSignalRef("source_gap", "where bench is recorded", (4, 5))
    assert ref.to_dict() == {"kind": "source_gap", "subject": "where bench is recorded", "turn_ids": [4, 5]}


def test_personal_entries_have_their_own_cap_and_never_take_an_organisation_slot():
    from src.session_analysis.signals import MAX_KNOWLEDGE_SIGNALS, MAX_PERSONAL_SIGNALS, PERSONAL_KIND

    value = [{"kind": PERSONAL_KIND, "subject": f"personal {i}", "turn_ids": [0]} for i in range(5)] + [
        {"kind": "user_taught", "subject": f"org {i}", "turn_ids": [0]} for i in range(6)
    ]
    parsed = parse_knowledge_signals(value, message_count=2)
    personal = [ref for ref in parsed if ref.kind == PERSONAL_KIND]
    organisation = [ref for ref in parsed if ref.kind != PERSONAL_KIND]
    assert len(personal) == MAX_PERSONAL_SIGNALS == 3
    assert len(organisation) == MAX_KNOWLEDGE_SIGNALS == 5
