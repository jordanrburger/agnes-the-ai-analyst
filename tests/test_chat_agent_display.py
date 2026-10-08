"""`app.chat.agent_display` — who a conversation ran as, resolved for display.

Tested at the resolver rather than only through `GET /api/chat/sessions`,
for the reason `TestResolverOwnership` in `test_chat_session_as_agent.py`
gives for doing the same: chat is RBAC-gated and not enabled in every
environment, and a skipped test proves nothing about the behaviour it names.
The one that matters most here — a deleted agent keeps its name — is a
regression test for a bug that shipped, so it has to actually run.
"""

from __future__ import annotations

import pytest

from app.chat.agent_display import initials, resolve_agent_display


def _owner(email: str = "analyst@test.com") -> str:
    from src.repositories import users_repo

    row = users_repo().get_by_email(email)
    assert row is not None, f"seeded user {email} is missing"
    return row["id"]


def _make(owner_user_id: str, agent_id: str, name: str, **kw) -> None:
    from src.repositories import agents_repo

    agents_repo().create(
        id=agent_id,
        owner_user_id=owner_user_id,
        name=name,
        slug=agent_id.replace("_", "-"),
        **kw,
    )


class TestNamingALiveAgent:
    def test_a_named_agent_resolves_to_its_name(self, seeded_app):
        owner = _owner()
        _make(owner, "agt_dh", "Delivery Health")

        got = resolve_agent_display(owner, ["agt_dh"])

        assert got["agt_dh"].name == "Delivery Health"
        assert got["agt_dh"].is_default is False
        assert got["agt_dh"].deleted is False

    def test_the_callers_own_default_is_flagged(self, seeded_app):
        """The flag, not the name, is what a client keys the instance's brand
        on — the seeded default row is literally called "Default", which
        answers "who am I talking to" with the mechanism."""
        from src.repositories import agents_repo

        owner = _owner()
        default = agents_repo().get_or_create_default(owner)

        got = resolve_agent_display(owner, [default["id"]])

        assert got[default["id"]].is_default is True

    def test_an_unnamed_agent_still_gets_something_to_render(self, seeded_app):
        owner = _owner()
        _make(owner, "agt_blank", "   ")

        assert resolve_agent_display(owner, ["agt_blank"])["agt_blank"].name == "Untitled agent"


class TestADeletedAgentKeepsItsName:
    """The regression this module exists for.

    Agents are SOFT-deleted, so the row and the name its owner chose survive.
    Resolving through `list_for_user` alone — which filters tombstones out —
    made `/chats` fall through to its "Default agent" label, so every
    conversation with a removed agent claimed to have run on the default one.
    A false statement about who answered, assembled out of information the
    database still holds.
    """

    def test_the_name_survives_the_delete(self, seeded_app):
        from src.repositories import agents_repo

        owner = _owner()
        _make(owner, "agt_rq", "Revenue QA")
        agents_repo().soft_delete("agt_rq")

        got = resolve_agent_display(owner, ["agt_rq"])

        assert "agt_rq" in got, "a deleted agent resolved to nothing, so its chats lose their label"
        assert got["agt_rq"].name == "Revenue QA"
        assert got["agt_rq"].deleted is True

    def test_it_does_not_read_as_the_default_agent(self, seeded_app):
        """The specific wrong answer the old code gave."""
        from src.repositories import agents_repo

        owner = _owner()
        _make(owner, "agt_rq2", "Revenue QA")
        agents_repo().soft_delete("agt_rq2")

        assert resolve_agent_display(owner, ["agt_rq2"])["agt_rq2"].is_default is False


class TestWhatMustNotBeNamed:
    def test_a_scratch_preview_identity_names_nothing(self, seeded_app):
        """`status='scratch'` is the throwaway identity a /skills Preview runs
        as, not an agent anyone made. Naming it would surface machinery the
        caller cannot explain and did not create."""
        owner = _owner()
        _make(owner, "agt_scratch", "Preview", status="scratch")

        assert resolve_agent_display(owner, ["agt_scratch"]) == {}

    def test_a_scratch_preview_session_is_hidden_outright(self, seeded_app):
        """Resolving it to nothing was not enough: the conversation still
        appeared, as an ordinary chat with a blank where its agent belongs.
        The agent row is invisible everywhere else by design — the session is
        the one place it leaked."""
        from app.chat.agent_display import hidden_session_agent_ids

        owner = _owner()
        _make(owner, "agt_scratch2", "Preview", status="scratch")
        _make(owner, "agt_real", "Delivery Health")

        hidden = hidden_session_agent_ids(owner, ["agt_scratch2", "agt_real"])

        assert hidden == {"agt_scratch2"}

    def test_hiding_never_swallows_a_real_conversation(self, seeded_app):
        """Deliberately narrow, and it fails OPEN. Hiding a conversation
        someone actually had is a far worse failure than showing an odd one."""
        from app.chat.agent_display import hidden_session_agent_ids

        owner = _owner()

        assert hidden_session_agent_ids(owner, []) == set()
        assert hidden_session_agent_ids(owner, [None, ""]) == set()
        assert hidden_session_agent_ids(owner, ["no-such-agent"]) == set()

    def test_the_whole_list_costs_a_handful_of_queries_not_one_per_session(self, seeded_app):
        """It used to be a query PER SESSION, on a list with no LIMIT, fetched
        on every rail page — hundreds of identical round trips for a year-old
        account. `list_for_user` excludes scratch rows by contract, so anything
        it returns needs no second look."""
        from unittest.mock import patch

        from src.repositories import agents_repo

        owner = _owner()
        _make(owner, "agt_busy", "Delivery Health")
        real = agents_repo()

        with patch("app.chat.agent_display.agents_repo") as factory:
            factory.return_value = real
            with patch.object(real, "get_by_id", wraps=real.get_by_id) as by_id:
                from app.chat.agent_display import hidden_session_agent_ids

                # Fifty conversations, all with the same live agent.
                hidden_session_agent_ids(owner, ["agt_busy"] * 50)

        assert by_id.call_count == 0, (
            f"{by_id.call_count} per-agent lookups for one distinct live agent — "
            "the batched read is back to being per-row"
        )

    def test_another_owners_default_is_not_this_callers_default(self, seeded_app):
        """An agent shared in from another owner carries THEIR default flag.
        Honouring it would label someone else's agent with this instance's own
        brand name — naming the product where the answer is "their agent"."""
        from src.repositories import agents_repo

        mine = _owner()
        theirs = _owner("admin@test.com")
        assert mine != theirs
        agents_repo().create(
            id="agt_theirs",
            owner_user_id=theirs,
            name="Their Default",
            slug="their-default",
            is_default=True,
        )

        got = resolve_agent_display(mine, ["agt_theirs"])

        assert got["agt_theirs"].name == "Their Default"
        assert got["agt_theirs"].is_default is False

    @pytest.mark.parametrize("ids", [[], [None], ["no-such-agent"], [None, "no-such-agent"]])
    def test_nothing_to_resolve_is_an_empty_map_not_an_error(self, seeded_app, ids):
        """A pre-agents session and a dangling id both mean "say nothing" —
        the state every renderer already handles."""
        assert resolve_agent_display(_owner(), ids) == {}


class TestTheMonogram:
    """`initials` — the 20px mark's two characters.

    Its own class because this is the half that meets user-authored free text,
    and the half a JavaScript reimplementation would have got subtly wrong.
    """

    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("Delivery Health", "DH"),
            ("Revenue QA", "RQ"),
            # One word: two letters, because a single one collides constantly
            # across a stack of agents whose names start with the same letter.
            ("Scout", "SC"),
            ("a", "A"),
            # Already uppercase, and a digit is as much of an initial as a
            # letter when someone names an agent "Q3 Close".
            ("Q3 Close", "QC"),
            # Non-Latin scripts monogram like any other alphabet.
            ("Ревеню Аналитика", "РА"),
            # …except an ideographic one, where one character is a whole word
            # and a second would be a syllable.
            ("売上分析", "売"),
            # Emoji carry no identity at 20px: they are skipped, not rendered.
            ("📊 Revenue", "RE"),
        ],
    )
    def test_the_rule(self, name, expected):
        assert initials(name) == expected

    @pytest.mark.parametrize("name", ["", "   ", "📊", "!!!", "— —"])
    def test_a_name_with_nothing_to_derive_yields_nothing(self, name):
        """Empty, so the surface draws the neutral glyph. An empty TILE would
        read as a rendering failure; no tile reads as "no specific agent"."""
        assert initials(name) == ""

    def test_two_agents_can_share_a_monogram(self):
        """Deliberately NOT disambiguated. A mark that changes when you rename
        a DIFFERENT agent is worse than one that occasionally repeats — the
        mark is a recognition aid and the full name is always beside it."""
        assert initials("Delivery Health") == initials("Data Hygiene")

    def test_the_default_agent_has_no_monogram(self, seeded_app):
        """Empty means "draw the neutral glyph", which is what the default
        agent wears. Deriving one would put a confident "DE" on the wire,
        standing for a word ("Default") that no surface ever shows."""
        from src.repositories import agents_repo

        owner = _owner()
        default = agents_repo().get_or_create_default(owner)

        assert resolve_agent_display(owner, [default["id"]])[default["id"]].initials == ""
