"""The shared half of a builder turn.

Two of these are regressions with a screenshot behind them:

  - a suggestion chip that was the BUILDER's question ("Who should this package
    go to — just Sales, or Sales + Finance?"), clicked by an author who then
    had their own question asked back at them;
  - a reply rendered with literal ``**asterisks**``, because the prompt says
    plain text, the model wrote markdown anyway, and the transcript inserts the
    reply as TEXT (model output is never trusted as HTML).
"""

from __future__ import annotations

import random
import re
import time

from app.api import builder_core
from app.api.builder_core import (
    BuilderMessage,
    Slot,
    is_opening_turn,
    merged_draft,
    open_slots,
    plain_reply,
    slots_payload,
    slots_prompt_section,
    stub_enabled,
    turn_response,
    usable_suggestions,
)

_SLOTS = (
    Slot(key="what", label="what it does", known=lambda d: bool(d.get("body")), ask="the job."),
    Slot(key="name", label="a name", known=lambda d: bool(d.get("name")), ask="a handle."),
)


class TestSuggestionsAreWhatTheAuthorSays:
    def test_the_builders_own_question_is_dropped(self):
        kept = usable_suggestions(
            ["Who should this package go to—just Sales, or Sales + Finance?", "Just the sales team"],
            reply="Before I name it: who is it for?",
        )
        assert kept == ["Just the sales team"]

    def test_enumerated_options_survive_even_though_the_reply_contains_them(self):
        """The trap in the obvious fix. When the reply lists the options, the
        chips repeating them are exactly the right answers — a filter that
        dropped anything appearing in the reply would delete them."""
        reply = "Who is it for? Just the Sales team, or Sales + Finance together?"
        assert usable_suggestions(["Just the Sales team", "Sales and Finance"], reply=reply) == [
            "Just the Sales team",
            "Sales and Finance",
        ]

    def test_instructions_survive(self):
        assert usable_suggestions(["Make it stricter about numbers"], reply="Drafted it.") == [
            "Make it stricter about numbers"
        ]

    def test_capped_at_three(self):
        assert len(usable_suggestions([f"do thing {i}" for i in range(9)], reply="ok")) == 3

    def test_junk_is_survivable(self):
        for raw in (None, "nope", 7, [None, 3, {}], {}):
            assert usable_suggestions(raw, reply="ok") == []

    def test_markdown_in_a_chip_is_stripped_not_shown(self):
        assert usable_suggestions(["**Just** sales"], reply="ok") == ["Just sales"]


class TestReplyIsProse:
    def test_emphasis_markers_are_removed(self):
        assert plain_reply("I need to know: **who is it for?** Then I can name it.") == (
            "I need to know: who is it for? Then I can name it."
        )

    def test_underscore_emphasis_too(self):
        assert plain_reply("__really__ important") == "really important"

    def test_headings_and_bullets_are_flattened(self):
        assert plain_reply("## Steps\n- one\n- two") == "Steps\none\ntwo"

    def test_it_is_not_a_sanitizer(self):
        """Deliberately unchanged: the transcript inserts this as text, so
        markup is shown literally rather than parsed. Stripping the two markers
        the contract forbids must not turn into HTML handling here."""
        assert "<b>" in plain_reply("a <b>tag</b> stays a tag")

    def test_non_strings_and_empties(self):
        for raw in (None, 7, [], ""):
            assert plain_reply(raw) == ""


_N = 100_000

#: Openers that can never close: the closer must be preceded by a non-space, and every `**`
#: here is preceded by whitespace. The old pattern rescanned to the end of the reply for each
#: one (16,000 repetitions, 64 KB: 4.6 s; it quadruples per doubling). `(reply, plain_reply)`:
#: only the last one has anything to strip. The expected value is written out rather than
#: taken from the old pattern, which cannot finish these.
_HOSTILE_REPLIES = {
    "star openers after a space": ("**a " * _N, ("**a " * _N).strip()),
    "star openers after a newline": ("**a\n" * _N, ("**a\n" * _N).strip()),
    "star openers after a tab": ("**a\t" * _N, ("**a\t" * _N).strip()),
    "underscore openers after a space": ("__a " * _N, ("__a " * _N).strip()),
    "space, star opener, letter": (" **a" * _N, (" **a" * _N).strip()),
    "both kinds": ("**a __a " * _N, ("**a __a " * _N).strip()),
    "opener, then a closer no opener can use": ("**a" + " " * _N + "**", "**a" + " " * _N + "**"),
    "openers followed by a space": ("** " * _N, ("** " * _N).strip()),
    "openers with a closer": ("**a** " * _N, ("a " * _N).strip()),
}


class TestReplyProseIsLinear:
    """`plain_reply` runs on every suggestion chip a builder turn returns (the reply itself is
    no longer stripped). A chip is model text too, steered by whoever writes the prompt, and
    `re` holds the GIL for a whole match (security playbook, section 5).

    `_EMPHASIS_RE` (`(\\*\\*|__)(?=\\S)(.+?)(?<=\\S)\\1`) is a lazy body after an opener whose
    closer a lookbehind can refuse, so an opener that never closes rescans to the end of the
    reply, and a reply made of them is quadratic. The valid closers are now found once."""

    def test_a_reply_of_openers_that_cannot_close_stays_linear(self):
        for name, (reply, expected) in _HOSTILE_REPLIES.items():
            started = time.monotonic()
            out = plain_reply(reply)
            elapsed = time.monotonic() - started

            assert elapsed < 2.0, f"{name}: {elapsed:.1f} s"
            assert out == expected, name

    def test_emphasis_is_still_removed_in_a_long_reply(self):
        reply = "intro " + "**who is it for?** " * 20_000 + "done"
        assert plain_reply(reply) == "intro " + "who is it for? " * 20_000 + "done"


_OLD_EMPHASIS_RE = re.compile(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1", re.DOTALL)


def _old_emphasis(text):
    """What `plain_reply` did to emphasis while it still used the regex. Kept HERE, as the
    oracle the replacement is compared with, never imported from the module under test."""
    return _OLD_EMPHASIS_RE.sub(r"\2", text)


def _old_plain_reply(text):
    return builder_core._LEADING_MARKUP_RE.sub("", _old_emphasis(text)).strip()


_EMPHASIS_EDGE_CASES = [
    "",
    "**",
    "****",
    "******",
    "**a**",
    "**a **",
    "** a**",
    "**a** **b**",
    "**a",
    "a**",
    "__a__",
    "__a**",
    "**a__",
    "***a***",
    "*a*",
    "**\n**",
    "**a\n**",
    "**a\n\n**",
    "**a\n**b",
    "___a___",
    "**a****",
    "** **",
    "** **",
    "**a**b**c**",
    "**a** b **c",
    "**a **b**",
    "**a b**",
    "**a  **b**",
    "__a __b__",
    "** a**",
    "**a **",
    "**a\x1c**",
    "**a**\n**b**",
    "before **bold** after",
    "**bold**, then **more bold**.",
    "**a ** ",
    "x**a**",
    "**a**x",
    "****a****",
    "**a *** b**",
]
_EMPHASIS_ALPHABET = [
    "**",
    "**",
    "__",
    "__",
    "*",
    "_",
    " ",
    " ",
    "\n",
    "\t",
    " ",
    "\xa0",
    "\x1c",
    "a",
    "b",
    "`",
    "**a**",
]


class TestReplyProseReadsEmphasisAsTheRegexDid:
    """Removing the regex was a change of algorithm, not of behaviour, so the OLD pattern is the
    oracle: the edge cases above, and 30,000 seeded strings over the characters that matter."""

    def test_emphasis_is_removed_exactly_as_the_regex_did(self):
        rng = random.Random(2896)
        fuzz = ["".join(rng.choice(_EMPHASIS_ALPHABET) for _ in range(rng.randint(0, 14))) for _ in range(30_000)]
        changed = 0
        for case in _EMPHASIS_EDGE_CASES + fuzz:
            expected = _old_emphasis(case)
            changed += expected != case
            assert builder_core._strip_emphasis(case) == expected, repr(case)
        assert changed > 5_000, "the fuzz alphabet stopped producing emphasis; the comparison proves little"

    def test_plain_reply_gives_the_replies_it_did(self):
        rng = random.Random(2897)
        alphabet = _EMPHASIS_ALPHABET + ["## ", "- ", "1. ", "# "]
        for case in _EMPHASIS_EDGE_CASES + [
            "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 14))) for _ in range(10_000)
        ]:
            assert plain_reply(case) == _old_plain_reply(case), repr(case)


class TestTheInterview:
    def test_open_slots_are_in_declared_order(self):
        assert [s.key for s in open_slots(_SLOTS, {})] == ["what", "name"]
        assert [s.key for s in open_slots(_SLOTS, {"body": "x"})] == ["name"]
        assert open_slots(_SLOTS, {"body": "x", "name": "y"}) == []

    def test_a_raising_predicate_counts_as_open_rather_than_failing_the_turn(self):
        boom = (Slot(key="b", label="b", known=lambda d: 1 / 0, ask="."),)
        assert [s.key for s in open_slots(boom, {})] == ["b"]

    def test_payload_reports_every_slot_with_its_state(self):
        assert slots_payload(_SLOTS, {"name": "n"}) == [
            {"key": "what", "label": "what it does", "known": False},
            {"key": "name", "label": "a name", "known": True},
        ]

    def test_the_prompt_names_the_first_open_slot_as_the_job(self):
        lines = "\n".join(slots_prompt_section(_SLOTS, {}))
        assert "YOUR JOB THIS TURN" in lines
        assert "what it does" in lines.split("YOUR JOB THIS TURN")[1]

    def test_a_finished_draft_is_told_not_to_open_a_new_question(self):
        lines = "\n".join(slots_prompt_section(_SLOTS, {"body": "x", "name": "y"}))
        assert "Nothing is missing" in lines
        assert "YOUR JOB THIS TURN" not in lines

    def test_no_slots_declared_is_not_an_error(self):
        assert slots_prompt_section((), {}) == []


class TestTheOpeningTurn:
    def test_empty_with_no_history_is_the_builder_speaking_first(self):
        assert is_opening_turn("", [])
        assert is_opening_turn("   ", [])

    def test_empty_later_is_not(self):
        assert not is_opening_turn("", [BuilderMessage(role="user", text="hi")])

    def test_a_real_message_is_never_an_opening(self):
        assert not is_opening_turn("hello", [])


class TestTheEnvelope:
    def test_progress_is_reported_after_the_patch_is_merged(self):
        body = turn_response(
            {"reply": "Named it.", "suggestions": []},
            patch={"name": "n"},
            engine="model",
            slots=_SLOTS,
            draft=merged_draft({}, {"name": "n"}),
            fallback_reply="Updated.",
        )
        assert body["engine"] == "model"
        assert [s["known"] for s in body["slots"]] == [False, True]

    def test_a_missing_reply_falls_back(self):
        body = turn_response({}, patch={}, engine="stub", slots=(), draft={}, fallback_reply="Updated the draft.")
        assert body["reply"] == "Updated the draft."

    def test_extra_fields_ride_along(self):
        body = turn_response(
            {"reply": "ok"},
            patch={},
            engine="stub",
            slots=(),
            draft={},
            fallback_reply="x",
            extra={"agent": {"id": "a"}},
        )
        assert body["agent"] == {"id": "a"}

    def test_the_reply_keeps_its_markdown_and_chips_stay_plain(self):
        """Every builder page renders the reply through `AgnesMarkdown.render`,
        so stripping it server-side only flattened lists, bold and headings —
        the streamed row showed a list, then the final row swapped in the
        flattened copy. Chips are plain buttons and are still stripped."""
        reply = "I would start with 1-4:\n\n1. **First** thing\n2. Second\n- bullet\n## Heading"
        body = turn_response(
            {"reply": reply, "suggestions": ["**Just** sales"]},
            patch={},
            engine="model",
            slots=(),
            draft={},
            fallback_reply="x",
        )
        assert body["reply"] == reply
        assert body["suggestions"] == ["Just sales"]


class TestTheStubGate:
    def test_testing_forces_it(self, monkeypatch):
        monkeypatch.setenv("TESTING", "1")
        monkeypatch.delenv("AGNES_BUILDER_STUB", raising=False)
        assert stub_enabled()

    def test_local_dev_mode_alone_no_longer_implies_it(self, monkeypatch):
        """The whole point of the change: LOCAL_DEV_MODE is also what provides
        local auto-auth, so implying the stub from it left no way to run a
        local instance with auth AND a real turn."""
        monkeypatch.delenv("TESTING", raising=False)
        monkeypatch.delenv("AGNES_BUILDER_STUB", raising=False)
        monkeypatch.setenv("LOCAL_DEV_MODE", "1")
        assert not stub_enabled()

    def test_its_own_flag_enables_it(self, monkeypatch):
        monkeypatch.delenv("TESTING", raising=False)
        monkeypatch.setenv("AGNES_BUILDER_STUB", "1")
        assert stub_enabled()


class TestFencedTrailers:
    """The engine path's patch channel: a fenced block in model output."""

    def test_extracts_the_patch_and_strips_the_block(self):
        from app.api.builder_core import extract_fenced_json

        text = 'Set the name.\n\n```builder_patch\n{"name": "Finance helper"}\n```\n'
        patch, rest = extract_fenced_json(text, "builder_patch")
        assert patch == {"name": "Finance helper"}
        assert rest.strip() == "Set the name."

    def test_no_block_is_none_and_the_text_untouched(self):
        from app.api.builder_core import extract_fenced_json

        assert extract_fenced_json("Just prose.", "builder_patch") == (None, "Just prose.")

    def test_a_malformed_block_is_dropped_not_raised(self):
        from app.api.builder_core import extract_fenced_json

        patch, rest = extract_fenced_json("Hi\n```builder_patch\n{not json\n```", "builder_patch")
        assert patch is None
        assert rest.strip() == "Hi"

    def test_a_non_object_block_is_dropped(self):
        from app.api.builder_core import extract_fenced_json

        assert extract_fenced_json("```builder_patch\n[1,2]\n```", "builder_patch")[0] is None

    def test_only_the_first_block_counts(self):
        from app.api.builder_core import extract_fenced_json

        text = '```builder_patch\n{"name": "A"}\n```\nmore\n```builder_patch\n{"name": "B"}\n```'
        patch, rest = extract_fenced_json(text, "builder_patch")
        assert patch == {"name": "A"}
        assert "more" in rest

    def test_strip_removes_a_next_actions_block(self):
        from app.api.builder_core import strip_fenced

        assert strip_fenced("Prose\n```next_actions\n- a\n- b\n```\n", "next_actions").strip() == "Prose"


class TestMessageLimits:
    def test_a_six_thousand_character_message_is_accepted_by_every_builder(self):
        from app.api.agent_builder import BuilderTurnRequest as AgentTurn
        from app.api.entity_builder import EntityTurnRequest as EntityTurn
        from app.api.mcp_builder import McpTurnRequest as McpTurn
        from app.api.package_builder import PackageTurnRequest as PackageTurn
        from app.api.semantic_model_builder import SemanticModelTurnRequest as SemanticTurn

        for model in (AgentTurn, McpTurn, PackageTurn, SemanticTurn):
            assert len(model(message="m" * 6000).message) == 6000
        assert len(EntityTurn(type="skill", message="m" * 6000).message) == 6000

    def test_a_message_over_the_limit_is_refused(self):
        import pytest
        from pydantic import ValidationError

        from app.api.agent_builder import BuilderTurnRequest

        BuilderTurnRequest(message="m" * builder_core.MAX_MESSAGE_CHARS)
        with pytest.raises(ValidationError):
            BuilderTurnRequest(message="m" * (builder_core.MAX_MESSAGE_CHARS + 1))

    def test_a_replayed_turn_keeps_a_long_message_whole_up_to_the_message_limit(self):
        long_text = "h" * builder_core.MAX_MESSAGE_CHARS
        assert BuilderMessage(role="user", text=long_text).text == long_text
        clipped = BuilderMessage(role="user", text="h" * (builder_core.MAX_MESSAGE_CHARS + 1)).text
        assert len(clipped) == builder_core.MAX_MESSAGE_CHARS

    def test_a_long_first_message_reaches_the_prompt_whole(self):
        first = "f" * 15000
        history = [BuilderMessage(role="user", text=first), BuilderMessage(role="assistant", text="ok")]
        assert f"Author: {first}" in builder_core.history_prompt_section(history)

    def test_the_replayed_history_has_a_total_budget_that_drops_the_oldest_turns(self):
        turns = [BuilderMessage(role="user", text=f"{i}" * 20000) for i in range(1, 9)]
        lines = builder_core.history_prompt_section(turns)
        replayed = [line for line in lines if line.startswith("Author: ")]
        assert sum(len(line) - len("Author: ") for line in replayed) <= builder_core.MAX_HISTORY_TOTAL_CHARS
        assert replayed[-1] == f"Author: {'8' * 20000}"
        assert not any(line.startswith("Author: 1") for line in replayed)
