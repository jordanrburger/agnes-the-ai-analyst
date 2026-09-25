"""``next-action-mining`` (spec 2026-09-16 §3): accepted, unedited chips per
cited ref become pending knowledge items with follow-ups attached."""

from __future__ import annotations

from datetime import UTC, datetime

from app.chat.types import ChatMessage
from app.worker import kinds_next_action_mining as mod

ANSWER_A = "x\n\n```next_actions\n- Break it down by country\n- Chart it\n```\n\n```sources\ntable: fin_revenue\n```\n"
ANSWER_B = "y\n\n```next_actions\n- Break it down by country\n```\n\n```sources\ntable: fin_revenue\nmetric: revenue/mrr\n```\n"


def _msg(session_id, turn_id, content):
    return ChatMessage(
        id=f"{session_id}-{turn_id}",
        session_id=session_id,
        role="assistant",
        content=content,
        tool_calls=None,
        tokens_in=None,
        tokens_out=None,
        model=None,
        created_at=datetime.now(UTC),
        turn_id=turn_id,
    )


_MESSAGES = {
    ("s1", "t1"): _msg("s1", "t1", ANSWER_A),
    ("s2", "t1"): _msg("s2", "t1", ANSWER_B),
    ("s3", "t1"): _msg("s3", "t1", ANSWER_A),
}


def _ev(user, session, text, *, edited=False, source="model"):
    return {
        "user_id": user,
        "username": f"{user}@x",
        "occurred_at": datetime(2026, 9, 10, tzinfo=UTC),
        "props": {"session_id": session, "turn_id": "t1", "text": text, "edited": edited, "source": source},
    }


def _load(session_id, turn_id):
    return _MESSAGES.get((session_id, turn_id))


def test_aggregate_counts_distinct_users_per_ref_and_text_and_skips_edited():
    events = [
        _ev("u1", "s1", "Break it down by country"),
        _ev("u2", "s2", "break it down by COUNTRY"),
        _ev("u2", "s2", "Break it down by country"),
        _ev("u3", "s3", "Break it down by country", edited=True),
        _ev("u1", "s1", "Chart it"),
        _ev("u9", "s-missing", "Chart it"),
    ]
    agg = mod.aggregate(events, _load)
    c = agg["table:fin_revenue"]["break it down by country"]
    assert c.users == {"u1", "u2"} and c.count == 3
    assert c.display == "Break it down by country", "the most frequent spelling is shown"
    assert agg["metric:revenue/mrr"]["break it down by country"].users == {"u2"}
    assert agg["table:fin_revenue"]["chart it"].users == {"u1"}
    assert "s-missing" not in str(agg)


def test_candidates_apply_the_threshold_ordering_and_cap():
    counts = {
        "a": mod.Candidate(display="A", users={"u1", "u2", "u3"}, count=3),
        "b": mod.Candidate(display="B", users={"u1", "u2"}, count=9),
        "c": mod.Candidate(display="C", users={"u1", "u2", "u3", "u4"}, count=4),
    }
    got = mod.candidates_for(counts, min_distinct_users=3)
    assert [c.display for c in got] == ["C", "A"]
    # Readers first, then accepts (spec §3.2): A's three readers outrank B's
    # nine accepts from two.
    assert [c.display for c in mod.candidates_for(counts, min_distinct_users=2)] == ["C", "A", "B"]
    many = {str(i): mod.Candidate(display=str(i), users={"u1", "u2", "u3"}, count=10 - i) for i in range(8)}
    assert len(mod.candidates_for(many, min_distinct_users=3)) == mod.MAX_FOLLOW_UPS_PER_ITEM


def test_proposal_id_is_stable_and_km_shaped():
    a = mod.proposal_item_id("table:fin_revenue")
    assert a == mod.proposal_item_id("table:fin_revenue") and a != mod.proposal_item_id("table:other")
    assert a.startswith("km_") and len(a) == 15


class _Knowledge:
    def __init__(self, existing=None):
        self.items = dict(existing or {})
        self.created, self.updated = [], []

    def get_by_id(self, item_id):
        return self.items.get(item_id)

    def create(self, **kw):
        self.created.append(kw)
        self.items[kw["id"]] = dict(kw)

    def update(self, item_id, **fields):
        self.updated.append((item_id, fields))
        self.items[item_id].update(fields)

    def update_status(self, item_id, status):
        self.items[item_id]["status"] = status

    def list_items(self, *, statuses=None, source_type=None, limit=100, offset=0, **_):
        rows = [
            dict(it)
            for it in self.items.values()
            if (not statuses or it.get("status") in statuses)
            and (not source_type or it.get("source_type") == source_type)
        ]
        return rows[offset : offset + limit]


class _FollowUps:
    def __init__(self):
        self.replaced = []

    def replace_for_item(self, item_id, rows, *, created_by, source):
        self.replaced.append((item_id, rows, created_by, source))
        return len(rows)


class _Usage:
    def __init__(self, events):
        self.events = events

    def list_server_events(self, event_type, since, *, limit=20000, after=None):
        assert event_type == "chat.next_action.accept"
        # One page holds everything here; a second ask (after the cursor) is empty.
        return [] if after is not None else self.events[:limit]


class _Messages:
    def assistant_message_for_turn(self, session_id, turn_id):
        return _load(session_id, turn_id)


def _wire(monkeypatch, events, knowledge):
    fus = _FollowUps()
    monkeypatch.setattr(mod, "use_pg", lambda: True)
    monkeypatch.setattr(mod, "usage_repo", lambda: _Usage(events))
    monkeypatch.setattr(mod, "chat_message_repo", lambda: _Messages())
    monkeypatch.setattr(mod, "knowledge_repo", lambda: knowledge)
    monkeypatch.setattr(mod, "knowledge_follow_ups_repo", lambda: fus)
    return fus


def test_run_creates_a_pending_item_with_mined_follow_ups_and_no_user(monkeypatch):
    events = [_ev(u, s, "Break it down by country") for u, s in (("u1", "s1"), ("u2", "s2"), ("u3", "s3"))]
    knowledge = _Knowledge()
    fus = _wire(monkeypatch, events, knowledge)
    result = mod.run_next_action_mining({})
    assert result["created"] == 1 and result["updated"] == 0 and result["scanned_events"] == 3
    (created,) = knowledge.created
    assert created["status"] == "pending" and created["source_type"] == "chat_follow_up"
    assert created["category"] == "workflow" and created["entities"] == ["table:fin_revenue"]
    assert created.get("source_user") is None and "Break it down by country" in created["content"]
    assert created["confidence"] == 0.5
    (item_id, rows, created_by, source) = fus.replaced[0]
    assert item_id == mod.proposal_item_id("table:fin_revenue") and created_by is None and source == "mined"
    assert rows[0]["text"] == "Break it down by country" and rows[0]["applies_to"] == ["table:fin_revenue"]
    assert rows[0]["evidence"]["users"] == 3 and rows[0]["evidence"]["min_distinct_users"] == 3


def test_run_updates_a_pending_proposal_and_leaves_decided_ones_alone(monkeypatch):
    events = [_ev(u, s, "Break it down by country") for u, s in (("u1", "s1"), ("u2", "s2"), ("u3", "s3"))]
    pending_id = mod.proposal_item_id("table:fin_revenue")
    knowledge = _Knowledge({pending_id: {"id": pending_id, "status": "pending"}})
    fus = _wire(monkeypatch, events, knowledge)
    assert mod.run_next_action_mining({})["updated"] == 1 and knowledge.updated and fus.replaced
    knowledge = _Knowledge({pending_id: {"id": pending_id, "status": "approved"}})
    fus = _wire(monkeypatch, events, knowledge)
    result = mod.run_next_action_mining({})
    assert result["skipped"] == 1 and not knowledge.updated and not fus.replaced


def test_payload_can_lower_the_bar_for_a_manual_run(monkeypatch):
    events = [_ev("u1", "s1", "Chart it")]
    knowledge = _Knowledge()
    fus = _wire(monkeypatch, events, knowledge)
    assert mod.run_next_action_mining({})["created"] == 0
    result = mod.run_next_action_mining({"min_distinct_users": 1})
    assert result["created"] == 1 and result["min_distinct_users"] == 1
    assert fus.replaced[0][1][0]["evidence"]["min_distinct_users"] == 1


def test_run_is_a_noop_on_duckdb(monkeypatch):
    monkeypatch.setattr(mod, "use_pg", lambda: False)
    assert mod.run_next_action_mining({}) == {"skipped": "requires_postgres"}


def test_the_manual_bar_is_bounded_and_tolerant():
    assert mod.min_distinct_users_from({}) == mod.MIN_DISTINCT_USERS
    assert mod.min_distinct_users_from(None) == mod.MIN_DISTINCT_USERS
    assert mod.min_distinct_users_from({"min_distinct_users": 1}) == 1
    assert mod.min_distinct_users_from({"min_distinct_users": "2"}) == 2
    assert mod.min_distinct_users_from({"min_distinct_users": 0}) == 1, "zero would qualify every suggestion"
    assert mod.min_distinct_users_from({"min_distinct_users": -5}) == 1
    assert mod.min_distinct_users_from({"min_distinct_users": "abc"}) == mod.MIN_DISTINCT_USERS
    assert mod.min_distinct_users_from({"min_distinct_users": True}) == mod.MIN_DISTINCT_USERS


def test_run_reads_the_whole_window_through_the_cursor(monkeypatch):
    calls = []

    class _PagedUsage:
        def list_server_events(self, event_type, since, *, limit=20000, after=None):
            calls.append((limit, after))
            return []

    knowledge = _Knowledge()
    _wire(monkeypatch, [], knowledge)
    monkeypatch.setattr(mod, "usage_repo", lambda: _PagedUsage())
    assert mod.run_next_action_mining({})["scanned_events"] == 0
    assert calls == [(5000, None)], "paged through src.usage_events, not a single capped read"


def test_aggregate_consumes_a_generator_once_and_the_run_counts_streamed_events(monkeypatch):
    events = [_ev(u, s, "Break it down by country") for u, s in (("u1", "s1"), ("u2", "s2"), ("u3", "s3"))]
    agg = mod.aggregate((e for e in events), _load)
    assert agg["table:fin_revenue"]["break it down by country"].users == {"u1", "u2", "u3"}
    knowledge = _Knowledge()
    _wire(monkeypatch, events, knowledge)
    assert mod.run_next_action_mining({})["scanned_events"] == 3


def _proposal(ref, status, tags):
    return {
        "id": mod.proposal_item_id(ref),
        "status": status,
        "source_type": mod.SOURCE_TYPE,
        "source_ref": f"next-action-mining:{ref}",
        "content": "old",
        "tags": tags,
    }


def test_a_pending_proposal_whose_evidence_expired_is_retracted_and_reopened_when_it_returns(monkeypatch):
    stale = _proposal("table:sales", "pending", [mod.TAG])
    approved = {
        "id": "km_keep",
        "status": "approved",
        "source_type": mod.SOURCE_TYPE,
        "source_ref": "next-action-mining:table:x",
    }
    knowledge = _Knowledge({stale["id"]: stale, "km_keep": approved})
    fus = _wire(monkeypatch, [], knowledge)  # no accepts left in the window
    result = mod.run_next_action_mining({})
    assert result["retracted"] == 1 and result["created"] == 0
    assert knowledge.items[stale["id"]]["status"] == "expired"
    assert (
        mod.RETRACTED_TAG in knowledge.items[stale["id"]]["tags"]
        and "Retracted" in knowledge.items[stale["id"]]["content"]
    )
    assert fus.replaced == [(stale["id"], [], None, "mined")], "stale follow-ups are cleared"
    assert knowledge.items["km_keep"]["status"] == "approved", "a decided item is never touched"
    # The evidence comes back: the retracted proposal returns to the queue.
    events = [_ev(u, s, "Break it down by country") for u, s in (("u1", "s1"), ("u2", "s2"), ("u3", "s3"))]
    retracted = _proposal("table:fin_revenue", "expired", [mod.TAG, mod.RETRACTED_TAG])
    knowledge = _Knowledge({retracted["id"]: retracted})
    fus = _wire(monkeypatch, events, knowledge)
    result = mod.run_next_action_mining({})
    assert result["reopened"] == 1 and result["retracted"] == 0
    assert knowledge.items[retracted["id"]]["status"] == "pending"
    assert mod.RETRACTED_TAG not in knowledge.items[retracted["id"]]["tags"]
    assert fus.replaced[-1][0] == retracted["id"] and fus.replaced[-1][1][0]["text"] == "Break it down by country"


def test_an_admin_expired_proposal_without_the_retracted_tag_is_left_alone(monkeypatch):
    events = [_ev(u, s, "Break it down by country") for u, s in (("u1", "s1"), ("u2", "s2"), ("u3", "s3"))]
    item = _proposal("table:fin_revenue", "expired", [mod.TAG])
    knowledge = _Knowledge({item["id"]: item})
    fus = _wire(monkeypatch, events, knowledge)
    result = mod.run_next_action_mining({})
    assert result["skipped"] == 1 and result["reopened"] == 0 and not fus.replaced


def test_retraction_walks_every_pending_proposal_not_one_page(monkeypatch):
    stale = {}
    for i in range(mod._PENDING_PAGE + 7):
        item = _proposal(f"table:t{i}", "pending", [mod.TAG])
        stale[item["id"]] = item
    knowledge = _Knowledge(stale)
    _wire(monkeypatch, [], knowledge)
    result = mod.run_next_action_mining({})
    assert result["retracted"] == mod._PENDING_PAGE + 7
    assert all(it["status"] == "expired" for it in knowledge.items.values())


def test_fractional_thresholds_are_refused_not_truncated():
    assert mod.min_distinct_users_from({"min_distinct_users": 1.9}) == mod.MIN_DISTINCT_USERS
    assert mod.min_distinct_users_from({"min_distinct_users": 2.0}) == 2
    assert mod.min_distinct_users_from({"min_distinct_users": "1.9"}) == mod.MIN_DISTINCT_USERS
