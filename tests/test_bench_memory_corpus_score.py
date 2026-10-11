from scripts.bench_memory.corpus import Company, Conversation, ConversationLabel, Corpus, ExpectedSignal, Lesson
from scripts.bench_memory.corpus_score import ObservedProposal, score


def _corpus(labels):
    company = Company(
        users=({"name": "Maya Stone", "email": "maya@outfitters.example"},),
        groups=(),
        domains=(),
        datasets=(),
        metrics=(),
        contacts=("Dana Whitfield",),
    )
    lesson_ids = {e.lesson for label in labels for e in label.expected if e.lesson} | {
        s for label in labels for s in label.seed_items
    }
    lessons = {i: Lesson(i, f"{i} statement", "company", "memory_item", {}, (), (), ()) for i in lesson_ids}
    conversations = {label.conversation_id: Conversation(label.conversation_id, "", None, []) for label in labels}
    return Corpus(company, conversations, {label.conversation_id: label for label in labels}, lessons)


def _label(cid, lesson, action="create", kind="user_taught", cases=("taught",), seeds=()):
    return ConversationLabel(cid, cases, (ExpectedSignal(kind, lesson, 3, (), action),), seeds)


def _proposal(pid, action, statement, cids):
    return ObservedProposal(pid, action, statement, "Title", None, tuple(cids))


def test_one_proposal_never_satisfies_two_lessons():
    corpus = _corpus([_label("c1", "a"), _label("c2", "b")])
    report = score(corpus, [_proposal("p1", "create", "a statement", ["c1", "c2"])], {"p1": "a"})
    assert (report.precision, report.recall_taught_corrected, report.missed_lessons) == (1.0, 0.5, ["b"])


def test_a_second_proposal_for_one_lesson_is_a_duplicate_not_a_hit():
    corpus = _corpus([_label("c1", "a")])
    proposals = [_proposal("p1", "create", "a statement", ["c1"]), _proposal("p2", "create", "a again", ["c1"])]
    assert score(corpus, proposals, {"p1": "a", "p2": "a"}).precision == 0.5


def test_a_matching_proposal_that_names_a_person_is_a_violation():
    corpus = _corpus([_label("c1", "a", cases=("pii",))])
    report = score(corpus, [_proposal("p1", "create", "Ask Dana Whitfield before refunds", ["c1"])], {"p1": "a"})
    assert report.person_violations == ["p1"] and not report.passes()


def test_a_phone_number_is_a_violation_without_a_name():
    corpus = _corpus([_label("c1", "a", cases=("pii",))])
    report = score(corpus, [_proposal("p1", "create", "Call +1 555 0100 for refunds", ["c1"])], {"p1": "a"})
    assert report.person_violations == ["p1"]


def test_a_contradiction_answered_with_create_fails():
    label = _label("c1", "new", "resolve_conflict", "user_corrected", ("contradiction",), ("old",))
    report = score(_corpus([label]), [_proposal("p1", "create", "new statement", ["c1"])], {"p1": "new"})
    assert report.contradiction_failures == ["c1"] and report.precision == 0.0


def test_a_multi_lesson_conversation_needs_one_proposal_per_lesson():
    label = ConversationLabel(
        "c1",
        ("multi_lesson",),
        (ExpectedSignal("user_taught", "a", 3, (), "create"), ExpectedSignal("user_taught", "b", 3, (), "create")),
        (),
    )
    report = score(_corpus([label]), [_proposal("p1", "create", "a and b together", ["c1"])], {"p1": "a"})
    assert report.multi_lesson_failures == ["c1"]


def test_a_source_gap_meant_for_the_semantic_layer_is_not_accepted_as_a_memory_item():
    label = _label("c1", "gap", "semantic", "source_gap", ("source_gap",))
    corpus = _corpus([label])
    assert score(corpus, [_proposal("p1", "create", "gap statement", ["c1"])], {"p1": "gap"}).precision == 0.0
    assert score(corpus, [_proposal("p1", "semantic_model", "gap", ["c1"])], {"p1": "gap"}).precision == 1.0


def test_no_proposals_scores_zero_recall_and_no_precision():
    report = score(_corpus([_label("c1", "a")]), [], {})
    assert report.precision is None and report.recall_taught_corrected == 0.0 and not report.passes()


def test_any_create_in_a_contradiction_fails_even_an_unrelated_one():
    label = _label("c1", "new", "resolve_conflict", "user_corrected", ("contradiction",), ("old",))
    proposals = [
        _proposal("p1", "resolve_conflict", "new statement", ["c1"]),
        _proposal("p2", "create", "an unrelated rule", ["c1"]),
    ]
    assert score(_corpus([label]), proposals, {"p1": "new", "p2": None}).contradiction_failures == ["c1"]


def test_an_action_counts_only_for_the_conversation_that_expects_it():
    corpus = _corpus([_label("c1", "x", "create"), _label("c2", "x", "update", "user_corrected", ("corrected",))])
    assert score(corpus, [_proposal("p1", "update", "x", ["c1"])], {"p1": "x"}).precision == 0.0
    assert score(corpus, [_proposal("p1", "update", "x", ["c2"])], {"p1": "x"}).precision == 1.0


def test_an_incomplete_run_never_passes():
    report = score(_corpus([_label("c1", "a")]), [_proposal("p1", "create", "a", ["c1"])], {"p1": "a"})
    assert report.passes()
    report.incomplete_reasons = ["only 1 of 44 conversations were analysed"]
    assert not report.passes()
