from __future__ import annotations

import asyncio
import contextlib
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from app.chat.types import ChatSession, Surface
from services.teams_bot import events, sender
from services.teams_bot import sink as sink_mod

SERVICE_URL = "https://smba.trafficmanager.net/emea/"


def _activity(text: str = "hello", activity_id: str = "act-1") -> events.TeamsActivity:
    return events.TeamsActivity(
        type="message",
        service_url=SERVICE_URL,
        conversation_id="a:1",
        tenant_id="t-1",
        aad_object_id="aad-1",
        member_id="29:1",
        display_name="Dana",
        bot_added=False,
        text=text,
        activity_id=activity_id,
    )


@pytest.fixture
def outbox(monkeypatch):
    box = SimpleNamespace(
        sent=[],
        to=[],
        typing=[],
        typing_seen=asyncio.Event(),
        cards=[],
        accept_cards=None,
        posted=[],
        updated=[],
        deleted=[],
    )

    async def send_text(service_url, conversation_id, text):
        box.sent.append(text)
        box.to.append(conversation_id)
        return True

    async def send_typing(service_url, conversation_id):
        box.typing.append(conversation_id)
        box.typing_seen.set()
        return True

    async def send_activity(service_url, conversation_id, activity):
        box.cards.append(activity)
        return box.accept_cards is None or len(box.cards) <= box.accept_cards

    async def post_activity(service_url, conversation_id, activity):
        box.posted.append(activity["text"])
        return f"note-{len(box.posted)}"

    async def update_activity(service_url, conversation_id, activity_id, activity):
        box.updated.append((activity_id, activity.get("text")))
        return True

    async def delete_activity(service_url, conversation_id, activity_id):
        box.deleted.append(activity_id)
        return True

    monkeypatch.setattr(sender, "post_activity", post_activity)
    monkeypatch.setattr(sender, "update_activity", update_activity)
    monkeypatch.setattr(sender, "delete_activity", delete_activity)
    monkeypatch.setattr(sender, "send_text", send_text)
    monkeypatch.setattr(sender, "send_typing", send_typing)
    monkeypatch.setattr(sender, "send_activity", send_activity)
    return box


def test_sink_chunks_long_answers_and_strips_machinery(outbox):
    paragraphs = "\n\n".join(f"paragraph {i} " + "x" * 900 for i in range(10))
    fenced = "```python\n" + "\n".join(f"line_{i} = {i}" for i in range(600)) + "\n```"
    content = f"# Title\n\n{paragraphs}\n\n{fenced}\n\n```next_actions\n[]\n```"

    async def run():
        bridge = sink_mod.TeamsSinkBridge(service_url=SERVICE_URL, conversation_id="a:1", chat_id="c1")
        await bridge.send_json({"type": "assistant_message", "content": content})
        await bridge.close()

    asyncio.run(run())
    assert len(outbox.sent) > 2
    assert all(len(chunk) <= sink_mod.MESSAGE_CHUNK_LIMIT for chunk in outbox.sent)
    assert all(chunk.count("```") % 2 == 0 for chunk in outbox.sent)
    assert outbox.sent[0].startswith("**Title**")
    assert not any("next_actions" in chunk for chunk in outbox.sent)


def _rich_answer(rows: int = 40) -> str:
    table = "\n".join(f"| Region {i} | {1000 + i * 137:,} | +{i}.5% |" for i in range(rows))
    values = ", ".join(f'{{"r": "Region {i}", "v": {1000 + i * 137}}}' for i in range(12))
    chart = (
        f'```flint\n{{"data": {{"values": [{values}]}}, '
        '"chart_spec": {"chartType": "Bar Chart", "title": "Revenue by region", '
        '"encodings": {"x": {"field": "r"}, "y": {"field": "v"}}}}\n```'
    )
    return (
        "## Revenue\n\nRevenue grew **12%** in October.\n\n"
        f"| Region | Revenue | MoM change |\n|---|---:|---:|\n{table}\n\n{chart}\n\n"
        "```next_actions\n- Break revenue down by product\n- Compare with September\n```"
    )


def _card_body(activity):
    return activity["attachments"][0]["content"]["body"]


def test_answer_card_has_a_table_a_native_chart_and_prompts_within_the_size_limit():
    from app.chat.reply_cards import build_reply_card
    from services.teams_bot import cards

    card = build_reply_card(_rich_answer())
    images = cards.chart_images(card)
    messages = cards.card_messages(
        card, summary="Revenue", web_link="https://agnes.example.com/chat?session=c1", images=images
    )
    activities = [m.activity for m in messages]
    body = [item for a in activities for item in _card_body(a)]
    table = next(item for item in body if item["type"] == "Table")
    assert len(table["rows"]) == cards.TABLE_MAX_ROWS + 1
    assert [c.get("horizontalCellContentAlignment") for c in table["columns"]] == [None, "Right", "Right"]
    assert table["rows"][1]["cells"][2]["items"][0]["color"] == "Good"
    assert any("10 more rows" in item.get("text", "") for item in body)
    chart = next(item for item in body if item["type"] == "Chart.VerticalBar")
    assert chart["title"] == "Revenue by region" and chart["color"] == cards.CHART_COLORS[0]
    assert chart["data"][0] == {"x": "Region 0", "y": 1000.0} and len(chart["data"]) == 12
    code = chart["fallback"]["items"][-1]
    assert "Region 11" in code["codeSnippet"] and code["fallback"]["fontType"] == "Monospace"
    assert images == {}
    actions = activities[-1]["attachments"][0]["content"]["actions"]
    assert actions[0]["data"]["msteams"] == {
        "type": "messageBack",
        "text": "Break revenue down by product",
        "displayText": "Break revenue down by product",
    }
    assert actions[-1] == {
        "type": "Action.OpenUrl",
        "title": "Open in web chat",
        "url": "https://agnes.example.com/chat?session=c1",
    }
    for activity in activities:
        total, text = cards.activity_sizes(activity)
        assert total <= cards.ACTIVITY_MAX_BYTES and text <= cards.ACTIVITY_MAX_UTF16_BYTES


def test_native_charts_by_kind_and_their_fallbacks():
    from dataclasses import replace

    from app.chat.reply_cards import Chart, ReplyCard, Series, build_reply_card
    from services.teams_bot import cards

    nan_card = build_reply_card(_rich_answer(rows=2).replace('"v": 1000}', '"v": "NaN"}'))
    nan_body = [item for m in cards.card_messages(nan_card, summary="Revenue") for item in _card_body(m.activity)]
    assert next(item for item in nan_body if item["type"] == "Chart.VerticalBar")["data"][0]["y"] == 0.0

    two = Chart(
        title="Revenue",
        kind="line",
        categories=("Jan", "Feb", "Mar"),
        series=(Series("2025", (1.0, 2.0, 3.0)), Series("2026", (4.0, 5.0, 6.0))),
        subtitle="k EUR",
    )
    line = cards._chart_items(two, None)
    assert line[0]["type"] == "Chart.Line" and line[1]["text"] == "k EUR"
    assert [s["color"] for s in line[0]["data"]] == list(cards.CHART_COLORS[:2])
    assert line[0]["data"][1]["values"][2] == {"x": "Mar", "y": 6.0}
    assert cards._chart_items(replace(two, kind="bar"), None)[0]["type"] == "Chart.VerticalBar.Grouped"
    pie = cards._chart_items(replace(two, kind="pie", series=(Series("v", (3.0, 0.0, 1.0)),)), None)[0]
    assert pie["type"] == "Chart.Pie" and [p["legend"] for p in pie["data"]] == ["Jan", "Mar"]
    area = ReplyCard(elements=(replace(two, kind="area"),))
    images = cards.chart_images(area)
    assert images[0].startswith("data:image/png;base64,") and len(images[0]) <= cards.CHART_IMAGE_MAX_BYTES
    assert _card_body(cards.card_messages(area, summary="Area", images=images)[0].activity)[0]["type"] == "Image"
    huge = {0: "data:image/png;base64," + "A" * cards.ACTIVITY_MAX_BYTES}
    assert _card_body(cards.card_messages(area, summary="Area", images=huge)[0].activity)[-1]["type"] == "CodeBlock"


def test_sink_sends_rich_answers_as_cards_and_plain_answers_as_text(outbox):
    async def run(content):
        bridge = sink_mod.TeamsSinkBridge(service_url=SERVICE_URL, conversation_id="a:1", chat_id="c1")
        await bridge.send_json({"type": "assistant_message", "content": content})
        await bridge.close()

    asyncio.run(run("MRR fell **6%**."))
    assert outbox.sent == ["MRR fell **6%**."] and outbox.cards == []

    asyncio.run(run(_rich_answer(rows=2)))
    assert len(outbox.sent) == 1 and outbox.cards
    assert outbox.cards[0]["attachments"][0]["contentType"] == "application/vnd.microsoft.card.adaptive"

    outbox.accept_cards = len(outbox.cards)
    asyncio.run(run(_rich_answer(rows=2)))
    text = "\n".join(outbox.sent[1:])
    assert "Region 1" in text and "|---" not in text and "Revenue by region" in text and "chart_spec" not in text

    paragraphs = "\n\n".join(f"Paragraph {i} " + "x" * 900 for i in range(40))
    del outbox.sent[:]
    outbox.accept_cards = len(outbox.cards) + 1
    asyncio.run(run(f"{paragraphs}\n\n{_rich_answer(rows=2)}"))
    text = "\n".join(outbox.sent)
    assert "Paragraph 0 " not in text and "Paragraph 39 " in text and "Region 1" in text


KPI_ANSWER = (
    "Current MRR is **about $996.4K** for November 2026.\n\n"
    "- Sum of gross MRR per month. [source: mrr_aggregated]\n"
    "- Rows dated up to today. [source: unknown_ref]\n\n"
    "```sources\ntable: mrr_aggregated\nheadline: Current MRR is about $996.4K for November 2026.\n"
    "kpi: MRR | about $996.4K | ↓ $0.8K vs October 2026\nperiod: November 2026\ncompare: October 2026\n"
    "filter: rows dated up to today | origin: judgment\n```"
)
KPI_SOURCES = {
    "claims": [{"kind": "table", "ref": "mrr_aggregated", "verified": True}],
    "card": {
        "label": "MRR",
        "value": "about $996.4K",
        "change": "↓ $0.8K vs October 2026",
        "period": "November 2026",
        "compare": "October 2026",
        "filters": [{"text": "rows dated up to today", "origin": "judgment"}],
        "headline": "Current MRR is about $996.4K for November 2026.",
        "data_as_of": "2026-11-13T06:02:11+00:00",
    },
}


def test_sink_shows_the_answer_card_number_with_its_period_and_basis(outbox):
    async def run(sources):
        bridge = sink_mod.TeamsSinkBridge(
            service_url=SERVICE_URL, conversation_id="a:1", chat_id="c1", web_base="https://agnes.test", brand="Agnes"
        )
        await bridge.send_json({"type": "assistant_message", "content": KPI_ANSWER, "sources": sources})
        await bridge.close()

    asyncio.run(run(KPI_SOURCES))
    card = str(_card_body(outbox.cards[0]))
    reading_order = ["Current MRR is", "↓ $0.8K vs October 2026", "Sum of gross MRR", "Based on:", "Agnes chose:"]
    positions = [card.find(part) for part in reading_order]
    assert -1 not in positions and positions == sorted(positions)
    assert "https://agnes.test/catalog/t/mrr_aggregated" in card
    assert "source:" not in card and "unknown_ref" not in card

    del outbox.cards[:], outbox.sent[:]
    asyncio.run(run({"claims": []}))
    assert outbox.cards == [] and "[source: mrr_aggregated]" in outbox.sent[0]


def test_sink_keeps_backticks_inside_code_intact(outbox):
    code = 'print("```")\nfence = chr(96) * 3'
    content = f"```python\n{code}\n```"

    async def run():
        bridge = sink_mod.TeamsSinkBridge(service_url=SERVICE_URL, conversation_id="a:1", chat_id="c1")
        await bridge.send_json({"type": "assistant_message", "content": content})
        await bridge.close()

    asyncio.run(run())
    assert code in outbox.sent[0]
    assert outbox.sent[0].startswith("`" * 4 + "python") and outbox.sent[0].endswith("`" * 4)


def test_sink_sends_only_the_answer_after_the_last_tool(outbox):
    async def run():
        bridge = sink_mod.TeamsSinkBridge(service_url=SERVICE_URL, conversation_id="a:1", chat_id="c1")
        await bridge.send_json({"type": "token", "text": "I'll start by reading the metric.\n"})
        await bridge.send_json({"type": "tool_call", "name": "query"})
        await bridge.send_json({"type": "token", "text": "MRR fell 6%."})
        await bridge.send_json(
            {"type": "assistant_message", "content": "I'll start by reading the metric.\nMRR fell 6%."}
        )
        await bridge.send_json({"type": "token", "text": "Next turn."})
        await bridge.send_json({"type": "assistant_message", "content": "Next turn."})
        await bridge.close()

    asyncio.run(run())
    assert outbox.sent == ["MRR fell 6%.", "Next turn."]


def test_sink_drops_narration_when_the_answer_has_several_blocks(outbox):
    async def run():
        bridge = sink_mod.TeamsSinkBridge(service_url=SERVICE_URL, conversation_id="a:1", chat_id="c1")
        for frame in ("Checking the", " metric.", None, "Result A", "Result B"):
            if frame is None:
                await bridge.send_json({"type": "tool_call", "name": "query"})
            else:
                await bridge.send_json({"type": "token", "text": frame})
        content = "Checking the metric.\n\nResult A\n\nResult B"
        await bridge.send_json({"type": "assistant_message", "content": content})
        await bridge.close()

    asyncio.run(run())
    assert outbox.sent == ["Result A\n\nResult B"]


def test_sink_keeps_typing_until_the_answer_and_words_errors(outbox, monkeypatch):
    monkeypatch.setattr(sink_mod, "TYPING_INTERVAL_SECONDS", 0.001)
    beat = asyncio.Event()
    real_typing = sender.send_typing

    async def counted_typing(service_url, conversation_id):
        result = await real_typing(service_url, conversation_id)
        if len(outbox.typing) >= 2:
            beat.set()
        return result

    monkeypatch.setattr(sender, "send_typing", counted_typing)

    async def run():
        bridge = sink_mod.TeamsSinkBridge(service_url=SERVICE_URL, conversation_id="a:1", chat_id="c1")
        await bridge.send_json({"type": "token", "text": "he"})
        await asyncio.wait_for(beat.wait(), timeout=5)
        await bridge.send_json({"type": "assistant_message", "content": "done"})
        beats = len(outbox.typing)
        for _ in range(20):
            await asyncio.sleep(0)
        assert len(outbox.typing) == beats
        gone = {"type": "error", "kind": "server_restarting", "turn_id": "t1"}
        await bridge.send_json(gone)
        await bridge.send_json(gone)
        await bridge.send_json({"type": "done", "turn_id": "t2"})
        await bridge.send_json({"type": "error", "kind": "subprocess_crashed", "turn_id": "t2", "auto_respawn": True})
        await bridge.send_json({"type": "error", "kind": "boom", "message": "it broke"})
        await bridge.send_json(
            {
                "type": "error",
                "kind": "session_plugins_unverifiable",
                "message": "x" * 400 + " end",
                "actions": ["retry"],
            }
        )
        await bridge.send_json({"type": "cancelled"})
        await bridge.send_json(
            {"type": "assistant_message", "content": "half an answer", "interrupted_reason": "stopped_by_user"}
        )
        await bridge.close()

    asyncio.run(run())
    assert outbox.sent[0] == "done"
    assert sum("restarted" in line for line in outbox.sent) == 1
    assert "Warning: boom: it broke" in outbox.sent
    assert any(line.startswith("Warning: " + "x" * 400 + " end") for line in outbox.sent)
    assert outbox.sent[-1] == "(stopped)"


def test_sink_nudges_to_the_web_only_when_unattended(outbox):
    async def run():
        bridge = sink_mod.TeamsSinkBridge(
            service_url=SERVICE_URL, conversation_id="a:1", chat_id="c1", web_base="https://agnes.example.com"
        )
        await bridge.send_json({"type": "approval_request", "request_id": "r1", "attended": True})
        await bridge.send_json({"type": "approval_resolved", "request_id": "r1"})
        await bridge.send_json({"type": "approval_request", "request_id": "r2", "attended": False})
        await bridge.send_json({"type": "approval_resolved", "request_id": "r2"})
        await bridge.send_json({"type": "approval_request", "request_id": "r3", "command": "rm -rf *_tmp"})
        await bridge.send_json({"type": "approval_resolved", "request_id": "r3", "decision": "deny"})
        await bridge.send_json(
            {"type": "question_request", "request_id": "q1", "questions": [{"question": "Which year?"}]}
        )
        await bridge.send_json({"type": "question_resolved", "request_id": "q1", "decision": "timeout"})
        with bridge.explaining_limits():
            await bridge.send_json({"type": "error", "kind": "rate_limit", "message": "slow down"})
        await bridge.send_json({"type": "confirmation_required", "budget": 50})
        await bridge.close()
        channel = sink_mod.TeamsSinkBridge(service_url=SERVICE_URL, conversation_id="19:c@thread.v2", chat_id="c2")
        await channel.send_json({"type": "confirmation_required"})
        await channel.close()
        refused = sink_mod.TeamsSinkBridge(
            service_url=SERVICE_URL, conversation_id="a:1", chat_id="c3", web_base="https://agnes.example.com"
        )
        for _ in range(2):
            await refused.send_json({"type": "error", "kind": "session_plugins_unverifiable", "actions": ["retry"]})
        await refused.close()

    asyncio.run(run())
    assert len(outbox.sent) == 10
    assert all("https://agnes.example.com/chat?session=c3" in line for line in outbox.sent[8:])
    assert "https://agnes.example.com/chat?session=c1" in outbox.sent[0]
    assert outbox.sent[1] == "(approval closed)"
    assert "rm -rf \\*\\_tmp" in outbox.sent[2] and outbox.sent[3] == "(denied)"
    assert "Which year?" in outbox.sent[4] and outbox.sent[5].startswith("(question expired")
    assert "Reply `continue`" in outbox.sent[6] and "mention me with `continue`" in outbox.sent[7]


def test_sink_posts_files_from_the_run_as_links_only_in_a_personal_chat(outbox, monkeypatch):
    from app.chat import session_file_delivery as delivery

    report = delivery.DeliverableFile(session_id="c1", path="out/report.csv", name="report.csv", size_bytes=2048)

    async def deliverable_files(chat_id, owner):
        return [report]

    def mint_links(owner, files, *, surface):
        assert surface == "teams"
        return delivery.FileLinks(
            linked=[delivery.LinkedFile(file=report, url="https://agnes.example.com/f/1")], omitted=0, expires_in_s=600
        )

    monkeypatch.setattr(delivery, "deliverable_files", deliverable_files)
    monkeypatch.setattr(delivery, "mint_links", mint_links)

    async def run():
        for conversation in ("a:1", "19:c@thread.v2"):
            bridge = sink_mod.TeamsSinkBridge(
                service_url=SERVICE_URL, conversation_id=conversation, chat_id="c1", owner="dana@x.com"
            )
            await bridge.send_json({"type": "done", "turn_id": "t1"})
            await bridge.drain_file_delivery()
            await bridge.send_json({"type": "done", "turn_id": "t2"})
            await bridge.drain_file_delivery()

    asyncio.run(run())
    assert len(outbox.sent) == 2
    assert "[report.csv](https://agnes.example.com/f/1) (2.0 KB)" in outbox.sent[0]
    assert "https://" not in outbox.sent[1] and "1 file" in outbox.sent[1]

    refusals = [False]
    real_send = sender.send_text

    async def flaky_send(service_url, conversation_id, text):
        return refusals.pop() if refusals else await real_send(service_url, conversation_id, text)

    monkeypatch.setattr(sender, "send_text", flaky_send)

    async def retry():
        bridge = sink_mod.TeamsSinkBridge(
            service_url=SERVICE_URL, conversation_id="a:2", chat_id="c1", owner="dana@x.com"
        )
        for turn in ("t1", "t2"):
            await bridge.send_json({"type": "done", "turn_id": turn})
            await bridge.drain_file_delivery()

    asyncio.run(retry())
    assert len(outbox.sent) == 3 and "report.csv" in outbox.sent[2]


class FakeManager:
    def __init__(self, live: bool = False):
        self.created: list[tuple[str, Surface]] = []
        self.attached: list[tuple[str, object]] = []
        self.sent: list[tuple[str, str, dict]] = []
        self.killed: list[str] = []
        self.live_sessions: list[SimpleNamespace] = []
        self.starts_live = live
        self.kill_fails = False
        self.cancelled: list[str] = []
        self.cancel_outcome = "delivered"
        self.send_error: Exception | None = None
        self.attach_error: Exception | None = None
        self.outbox = None
        self.typing_before_create: list[int] = []
        self.detached: list[object] = []

    def list_live(self):
        return self.live_sessions

    async def create_session(self, *, user_email, surface, **kw):
        self.created.append((user_email, surface))
        if self.outbox is not None:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.outbox.typing_seen.wait(), timeout=5)
            self.typing_before_create.append(len(self.outbox.typing))
        return ChatSession(
            id="sess-1" if surface == Surface.TEAMS_DM else f"sess-{len(self.created)}",
            user_email=user_email,
            surface=surface,
            slack_channel_id=None,
            slack_thread_ts=None,
            title=None,
            started_at=datetime.now(UTC),
            last_message_at=None,
            message_count=0,
            archived=False,
        )

    async def attach(self, chat_id, sink):
        self.attached.append((chat_id, sink))
        if self.attach_error is not None:
            raise self.attach_error
        live = SimpleNamespace(chat_id=chat_id, sinks=[])
        self.live_sessions.append(live)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        live.sinks.append(SimpleNamespace(sink=sink))
        await sink.receive_json()

    async def wait_until_live(self, chat_id, *, timeout=30.0):
        await asyncio.sleep(0)
        return bool(self.live_sessions)

    async def send_user_message(self, chat_id, text, **kw):
        if self.send_error is not None:
            raise self.send_error
        self.sent.append((chat_id, text, kw))

    async def cancel(self, chat_id, *, running_only=False):
        self.cancelled.append(chat_id)
        return self.cancel_outcome

    async def kill(self, chat_id, *, reason):
        if self.kill_fails:
            raise RuntimeError("runner still up")
        self.killed.append(chat_id)

    async def detach_sink(self, chat_id, sink):
        self.detached.append(sink)
        for live in self.live_sessions:
            live.sinks = [entry for entry in live.sinks if entry.sink is not sink]


@pytest.fixture(autouse=True)
def fresh_coordination():
    from app.coordination.factory import reset_coordination_for_tests

    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


@pytest.fixture
def linked(monkeypatch):
    from app.auth import access
    from src import audit_helpers, repositories

    audited: list[str] = []
    monkeypatch.setattr(events, "_tenant_allowed", lambda tenant_id: True)
    monkeypatch.setattr(events.binding, "user_id_for", lambda tenant, aad: "u1")
    monkeypatch.setattr(
        repositories, "users_repo", lambda: SimpleNamespace(get_by_id=lambda uid: {"id": uid, "email": "dana@x.com"})
    )
    monkeypatch.setattr(access, "can_access", lambda *a, **k: True)
    monkeypatch.setattr(audit_helpers, "log_safe", lambda **kw: audited.append(kw["action"]))

    async def not_foreign(chat_id):
        return False

    monkeypatch.setattr(events, "_owned_by_other_gateway", not_foreign)
    return SimpleNamespace(audited=audited)


def _app(mgr, repo=None):
    return SimpleNamespace(state=SimpleNamespace(chat_manager=mgr, chat_repo=repo))


async def _dispatch(activity, app):
    await events.dispatch_activity(activity, app)
    await asyncio.sleep(0)


def test_linked_message_opens_a_teams_dm_session_attaches_a_sink_and_sends(outbox, linked):
    mgr = FakeManager()
    mgr.outbox = outbox
    asyncio.run(_dispatch(_activity(), _app(mgr)))
    assert mgr.typing_before_create and mgr.typing_before_create[0] >= 1
    assert mgr.created == [("dana@x.com", Surface.TEAMS_DM)]
    assert len(mgr.attached) == 1 and isinstance(mgr.attached[0][1], sink_mod.TeamsSinkBridge)
    assert mgr.sent == [("sess-1", "hello", {"client_msg_id": "teams:a:1:act-1"})]
    assert linked.audited == ["teams.message"]


def test_linked_message_skips_a_second_sink_and_forwards_the_origin_across_gateways(outbox, linked, monkeypatch):
    mgr = FakeManager()
    asyncio.run(_dispatch(_activity(), _app(mgr)))
    asyncio.run(_dispatch(_activity("again", "act-2"), _app(mgr)))
    assert len(mgr.attached) == 1

    async def foreign(chat_id):
        return True

    monkeypatch.setattr(events, "_owned_by_other_gateway", foreign)
    forwarded = FakeManager()
    asyncio.run(_dispatch(_activity(), _app(forwarded)))
    assert forwarded.attached == []
    assert forwarded.sent[0][2]["reply_origin"] == {
        "kind": "teams",
        "service_url": SERVICE_URL,
        "conversation_id": "a:1",
    }


def test_linked_message_refusals_and_new_command(outbox, linked):
    asyncio.run(_dispatch(_activity("   "), _app(FakeManager())))
    assert outbox.sent[-1] == events.SENDER_LIMIT_MESSAGES["message_empty"]
    asyncio.run(_dispatch(_activity(), _app(None)))
    assert outbox.sent[-1] == events.chat_unavailable_message()
    from app.chat.manager import SessionPluginsChanged

    stale = FakeManager()
    stale.attach_error = SessionPluginsChanged("sess-1")
    asyncio.run(_dispatch(_activity("hi", "stale-1"), _app(stale)))
    assert outbox.sent[-1] == str(stale.attach_error) and stale.sent == []

    archived: list[str] = []
    repo = SimpleNamespace(
        get_teams_dm_session=lambda email: SimpleNamespace(id="old-1"),
        archive_session=archived.append,
    )
    mgr = FakeManager()
    asyncio.run(_dispatch(_activity(" /New ", "new-1"), _app(mgr, repo)))
    assert archived == ["old-1"] and mgr.killed == ["old-1"]
    assert outbox.sent[-1] == events.new_conversation_message()
    assert mgr.created == [] and mgr.sent == []
    asyncio.run(_dispatch(_activity("new", "new-1"), _app(mgr, repo)))
    assert archived == ["old-1"] and mgr.killed == ["old-1"]

    mgr.kill_fails = True
    asyncio.run(_dispatch(_activity("new", "new-2"), _app(mgr, repo)))
    assert archived == ["old-1"]
    assert outbox.sent[-1] == events.reset_failed_message()
    mgr.kill_fails = False
    asyncio.run(_dispatch(_activity("new", "new-2"), _app(mgr, repo)))
    assert archived == ["old-1", "old-1"]

    def archive_down(session_id):
        raise RuntimeError("database unavailable")

    repo.archive_session = archive_down
    asyncio.run(_dispatch(_activity("new", "new-3"), _app(mgr, repo)))
    assert outbox.sent[-1] == events.reset_failed_message()
    repo.archive_session = archived.append
    asyncio.run(_dispatch(_activity("new", "new-3"), _app(mgr, repo)))
    assert archived == ["old-1", "old-1", "old-1"]

    sent = len(outbox.sent)
    asyncio.run(_dispatch(_activity("Stop", "stop-1"), _app(mgr, repo)))
    assert mgr.cancelled == ["old-1"] and len(outbox.sent) == sent and mgr.created == []
    mgr.cancel_outcome = "not_running"
    asyncio.run(_dispatch(_activity("stop", "stop-2"), _app(mgr, repo)))
    assert outbox.sent[-1] == events.nothing_to_stop_message()


def test_a_refused_or_failed_send_stops_the_typing_indicator(outbox, linked):
    mgr = FakeManager()
    mgr.send_error = RuntimeError("rate_limit_exceeded")
    asyncio.run(_dispatch(_activity(), _app(mgr)))
    sink = mgr.attached[0][1]
    assert sink._typing_task is None
    assert outbox.sent[-1] == events.SENDER_LIMIT_MESSAGES["rate_limit_exceeded"]
    mgr.send_error = ValueError("boom")
    with pytest.raises(ValueError):
        asyncio.run(_dispatch(_activity("again", "act-2"), _app(mgr)))
    assert sink._typing_task is None


def test_a_relinked_teams_account_takes_over_the_conversation(outbox, linked):
    mgr = FakeManager()
    asyncio.run(_dispatch(_activity(), _app(mgr)))
    first = mgr.attached[0][1]
    other = _activity("from my new account", "act-9")
    other = events.TeamsActivity(**{**other.__dict__, "conversation_id": "a:2"})
    asyncio.run(_dispatch(other, _app(mgr)))
    assert mgr.detached == [first]
    assert [sink.conversation_id for _, sink in mgr.attached] == ["a:1", "a:2"]


def test_concurrent_first_messages_share_one_teams_session():
    class RacyManager:
        def __init__(self):
            self.rows: list[str] = []

        async def create_session(self, *, user_email, surface):
            found = user_email in self.rows
            for _ in range(10):
                await asyncio.sleep(0)
            if not found:
                self.rows.append(user_email)
            return user_email

    mgr = RacyManager()

    async def run():
        await asyncio.gather(events._create_dm_session(mgr, "dana@x.com"), events._create_dm_session(mgr, "dana@x.com"))

    asyncio.run(run())
    assert mgr.rows == ["dana@x.com"]


def test_a_suggested_question_click_reaches_the_chat_as_its_text(outbox, linked):
    payload = {
        "type": "message",
        "id": "act-9",
        "channelId": "msteams",
        "serviceUrl": SERVICE_URL,
        "conversation": {"id": "a:1", "conversationType": "personal", "tenantId": "t-1"},
        "from": {"id": "29:1", "aadObjectId": "aad-1", "name": "Dana"},
        "recipient": {"id": "28:bot"},
        "text": "Compare with September",
        "value": {},
    }
    activity = events.parse_activity(payload)
    assert activity is not None
    mgr = FakeManager()
    asyncio.run(_dispatch(activity, _app(mgr)))
    assert mgr.sent == [("sess-1", "Compare with September", {"client_msg_id": "teams:a:1:act-9"})]


def test_html_paragraphs_and_breaks_keep_their_boundaries():
    assert events.message_text("<p>Check A</p><p>not B</p>") == "Check A\nnot B"
    assert events.message_text("one<br>two<br/>three &amp; four") == "one\ntwo\nthree & four"


def test_registry_builds_a_teams_sink_and_refuses_unknown_origins(monkeypatch):
    from app.chat.manager import ChatManager
    from app.chat.reply_origins import build_sink

    origin = {"kind": "teams", "service_url": SERVICE_URL, "conversation_id": "a:1"}
    built = build_sink(origin, chat_id="c1", owner_email="dana@x.com")
    assert isinstance(built, sink_mod.TeamsSinkBridge) and built.reply_origin == origin
    assert build_sink({"kind": "carrier-pigeon"}, chat_id="c1", owner_email="d@x.com") is None
    assert (
        build_sink({**origin, "service_url": "https://evil.example.com/"}, chat_id="c1", owner_email="d@x.com") is None
    )

    replayed: list[object] = []

    async def replay(live, sink, *, include_confirmation):
        replayed.append(sink)

    stub = SimpleNamespace(_replay_pending_approvals_to=replay)
    live = SimpleNamespace(chat_id="c1", user_email="dana@x.com", sinks=[])
    first = asyncio.run(ChatManager._ensure_reply_origin_sink(stub, live, origin))
    again = asyncio.run(ChatManager._ensure_reply_origin_sink(stub, live, origin))
    assert first is not None and again is None and len(live.sinks) == 1 and replayed == [first]
    assert asyncio.run(ChatManager._ensure_reply_origin_sink(stub, live, {"kind": "nope"})) is None


def _shared_payload(user: str, text: str, *, kind: str = "channel", activity_id: str = "m-1") -> dict:
    conversation = "19:general@thread.tacv2;messageid=100" if kind == "channel" else "19:group@thread.v2"
    payload = {
        "type": "message",
        "id": activity_id,
        "channelId": "msteams",
        "serviceUrl": SERVICE_URL,
        "conversation": {"id": conversation, "conversationType": kind, "tenantId": "t-1"},
        "from": {"id": f"29:{user}", "aadObjectId": f"aad-{user}", "name": user.title()},
        "recipient": {"id": "28:bot", "name": "Agnes"},
        "text": f"<at>Agnes</at> {text}",
        "entities": [{"type": "mention", "text": "<at>Agnes</at>", "mentioned": {"id": "28:bot", "name": "Agnes"}}],
        "channelData": {"tenant": {"id": "t-1"}},
    }
    if kind == "channel":
        payload["channelData"]["channel"] = {"id": "19:general@thread.tacv2"}
    return payload


@pytest.fixture
def shared(monkeypatch, linked):
    from src import repositories

    rows: list[SimpleNamespace] = []
    state = SimpleNamespace(enabled=False, personal_ok=True, rows=rows, archived=set(), record_fails=False)

    def record(**kw):
        if state.record_fails:
            raise RuntimeError("database unavailable")
        rows.append(SimpleNamespace(**kw))

    monkeypatch.setattr(events, "_place_enabled", lambda place_id: state.enabled and place_id.startswith("19:"))
    monkeypatch.setattr(events.binding, "user_id_for", lambda tenant, aad: None if aad == "aad-zed" else aad)
    monkeypatch.setattr(
        repositories,
        "users_repo",
        lambda: SimpleNamespace(get_by_id=lambda uid: {"id": uid, "email": uid.removeprefix("aad-") + "@x.com"}),
    )
    monkeypatch.setattr(
        repositories,
        "teams_threads_repo",
        lambda: SimpleNamespace(
            open_sessions=lambda conversation_id: [
                r for r in rows if r.conversation_id == conversation_id and r.chat_id not in state.archived
            ],
            record=record,
        ),
    )

    async def open_personal_chat(service_url, tenant_id, bot_id, member_id):
        return f"dm:{member_id}" if state.personal_ok else None

    monkeypatch.setattr(sender, "open_personal_chat", open_personal_chat)
    return state


def test_channel_mentions_answer_in_the_thread_and_keep_notices_private(outbox, shared, monkeypatch):
    activity = events.parse_activity(_shared_payload("dana", "what is MRR?"))
    assert activity is not None and activity.addressed and activity.text == "what is MRR?"
    assert activity.place_id == "19:general@thread.tacv2"

    mgr = FakeManager()
    asyncio.run(_dispatch(activity, _app(mgr)))
    assert mgr.created == [] and outbox.to == ["dm:29:dana"]
    assert outbox.sent[-1] == events.not_enabled_message("Agnes", "19:general@thread.tacv2")

    unmentioned = {**_shared_payload("dana", "hi"), "entities": []}
    asyncio.run(_dispatch(events.parse_activity(unmentioned), _app(mgr)))
    added = {**_shared_payload("dana", ""), "type": "conversationUpdate", "membersAdded": [{"id": "28:bot"}]}
    asyncio.run(_dispatch(events.parse_activity(added), _app(mgr)))
    assert len(outbox.sent) == 1

    shared.enabled = True
    asyncio.run(_dispatch(activity, _app(mgr)))
    assert mgr.created == [("dana@x.com", Surface.TEAMS_THREAD)]
    assert [(r.chat_id, r.conversation_id) for r in shared.rows] == [
        ("sess-1", "19:general@thread.tacv2;messageid=100")
    ]
    assert mgr.attached[0][1].conversation_id == "19:general@thread.tacv2;messageid=100"
    assert mgr.sent[-1][:2] == ("sess-1", "what is MRR?")
    assert len(outbox.posted) == 1 and outbox.deleted == []

    asyncio.run(_dispatch(events.parse_activity(_shared_payload("eve", "me too", activity_id="m-2")), _app(mgr)))
    assert len(mgr.created) == 1 and len(mgr.sent) == 1 and len(outbox.posted) == 1
    assert (outbox.to[-1], outbox.sent[-1]) == ("dm:29:eve", events.thread_taken_message("Agnes"))

    monkeypatch.setattr(events.binding, "issue_code", lambda account: "secret-code")
    asyncio.run(_dispatch(events.parse_activity(_shared_payload("zed", "hi", activity_id="m-3")), _app(mgr)))
    assert outbox.to[-1] == "dm:29:zed" and "secret-code" in outbox.sent[-1]
    shared.personal_ok = False
    asyncio.run(_dispatch(events.parse_activity(_shared_payload("zed", "hi", activity_id="m-4")), _app(mgr)))
    assert outbox.to[-1] == "19:general@thread.tacv2;messageid=100"
    assert outbox.sent[-1] == events.link_in_chat_message("Agnes")

    asyncio.run(_dispatch(activity, _app(mgr)))
    assert len(outbox.posted) == 1

    def click(user, chat_id, activity_id):
        payload = {**_shared_payload(user, "next", activity_id=activity_id), "entities": [], "text": "next"}
        asyncio.run(_dispatch(events.parse_activity({**payload, "value": {"agnes_prompt": chat_id}}), _app(mgr)))

    shared.personal_ok = True
    click("dana", "sess-1", "m-5")
    assert mgr.sent[-1][:2] == ("sess-1", "next") and len(outbox.posted) == 2
    for user, chat_id, activity_id in (("eve", "sess-1", "m-6"), ("dana", "sess-0", "m-7")):
        click(user, chat_id, activity_id)
        assert outbox.sent[-1] == events.stale_prompt_message()
    assert mgr.sent[-1][:2] == ("sess-1", "next") and len(outbox.posted) == 2


def test_a_channel_thread_shows_a_working_note_the_answer_replaces(outbox):
    async def run():
        conversation = "19:general@thread.tacv2;messageid=1"
        bridge = sink_mod.TeamsSinkBridge(service_url=SERVICE_URL, conversation_id=conversation, chat_id="c1")

        def note():
            return asyncio.ensure_future(sender.post_activity(SERVICE_URL, conversation, {"text": "working"}))

        assert bridge.adopt_working(note()) and not bridge.adopt_working(note())
        await bridge.send_json({"type": "token", "text": "he"})
        await bridge.send_json({"type": "assistant_message", "content": "the answer"})
        await bridge.send_json({"type": "assistant_message", "content": "more"})
        assert bridge.adopt_working(note())
        await bridge.send_json({"type": "done", "turn_id": "t1"})
        await bridge.close()

    asyncio.run(run())
    assert outbox.typing == []
    assert outbox.updated == [("note-1", "the answer")] and outbox.sent == ["more"]
    assert outbox.deleted == ["note-3"]


def test_group_chat_mentions_keep_one_conversation_per_person(outbox, shared):
    shared.enabled = True
    mgr = FakeManager()
    for user, activity_id in (("dana", "g-1"), ("eve", "g-2"), ("dana", "g-3")):
        payload = _shared_payload(user, "numbers?", kind="groupChat", activity_id=activity_id)
        asyncio.run(_dispatch(events.parse_activity(payload), _app(mgr)))
    assert mgr.created == [("dana@x.com", Surface.TEAMS_THREAD), ("eve@x.com", Surface.TEAMS_THREAD)]
    assert [chat_id for chat_id, _, _ in mgr.sent] == ["sess-1", "sess-2", "sess-1"]

    repo = SimpleNamespace(archive_session=shared.archived.add)
    payload = _shared_payload("eve", "new", kind="groupChat", activity_id="g-4")
    asyncio.run(_dispatch(events.parse_activity(payload), _app(mgr, repo)))
    assert shared.archived == {"sess-2"} and mgr.killed == ["sess-2"]
    for activity_id in ("g-5", "g-6"):
        payload = _shared_payload("eve", "more", kind="groupChat", activity_id=activity_id)
        asyncio.run(_dispatch(events.parse_activity(payload), _app(mgr, repo)))
        shared.archived.discard("sess-2")
    assert [chat_id for chat_id, _, _ in mgr.sent][-2:] == ["sess-3", "sess-3"]

    shared.record_fails = True
    payload = _shared_payload("zoe", "hi", kind="groupChat", activity_id="g-7")
    with pytest.raises(RuntimeError):
        asyncio.run(_dispatch(events.parse_activity(payload), _app(mgr, repo)))
    assert "sess-4" in shared.archived


def test_a_personal_notice_never_lands_in_a_shared_chat(outbox, shared, linked, monkeypatch):
    from app.auth import access

    shared.enabled = True
    shared.personal_ok = False
    monkeypatch.setattr(access, "can_access", lambda *a, **k: False)
    asyncio.run(_dispatch(events.parse_activity(_shared_payload("dana", "hi")), _app(FakeManager())))
    assert outbox.sent == [events.direct_chat_needed_message("Agnes")]
    assert outbox.to == ["19:general@thread.tacv2;messageid=100"]
