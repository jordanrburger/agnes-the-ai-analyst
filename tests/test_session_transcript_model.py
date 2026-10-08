"""Behaviour of the transcript viewer's pure helpers, run as shipped via node."""

from __future__ import annotations

from app.api.admin_sessions import _render_transcript, _turn_costs
from tests._transcript_js import run_model


def ev_text(role, text, uuid, ts="2026-09-22T10:00:00.000Z", **kw):
    return {"kind": "text", "role": role, "text": text, "uuid": uuid, "ts": ts, **kw}


def ev_use(tuid, ts, name="Bash", **kw):
    return {"kind": "tool_use", "tool_use_id": tuid, "tool_name": name, "input": {}, "ts": ts, "uuid": "a-" + tuid, **kw}


def ev_res(tuid, ts, is_error=False, **kw):
    return {"kind": "tool_result", "tool_use_id": tuid, "text": "out", "is_error": is_error, "ts": ts, "uuid": "r-" + tuid, **kw}


T0 = "2026-09-22T10:00:00.000Z"
T1 = "2026-09-22T10:00:01.000Z"
T3 = "2026-09-22T10:00:03.000Z"
T4 = "2026-09-22T10:00:04.000Z"


class TestBuildTurns:
    def test_turns_start_at_user_text_and_count_tools_and_errors(self):
        events = [
            ev_text("user", "q1", "u1", T0),
            ev_use("t1", T1),
            ev_res("t1", T3, is_error=True),
            ev_text("assistant", "a1", "a1", T4, model="m", usage={"input": 3, "output": 2, "cache_read": 0, "cache_creation": 1}),
            ev_text("user", "q2", "u2", T4),
        ]
        turns = run_model("M.buildTurns(M.buildCards(events)).map(t => ({key:t.key, n:t.cards.length, tools:t.toolCount, errs:t.errorCount, prompt:t.prompt, reply:t.reply, wall:t.wallMs, usage:t.usage, models:t.models}))", events=events)
        assert turns[0] == {
            "key": "u1", "n": 3, "tools": 1, "errs": 1, "prompt": "q1", "reply": "a1", "wall": 4000,
            "usage": {"input": 3, "output": 2, "cache_read": 0, "cache_creation": 1}, "models": ["m"],
        }
        assert turns[1]["key"] == "u2" and turns[1]["usage"] is None and turns[1]["wall"] == 0

    def test_cards_before_first_user_form_start_turn(self):
        events = [ev_text("assistant", "hello", "a0"), ev_text("user", "q", "u1")]
        keys = run_model("M.buildTurns(M.buildCards(events)).map(t => [t.key, t.prompt])", events=events)
        assert keys == [["_start", None], ["u1", "q"]]

    def test_meta_user_text_does_not_start_a_turn(self):
        events = [ev_text("user", "q", "u1"), ev_text("user", "<command-name>", "m1", is_meta=True)]
        assert run_model("M.buildTurns(M.buildCards(events)).length", events=events) == 1

    def test_two_text_blocks_one_line_one_turn(self):
        events = [ev_text("user", "part 1", "u1"), ev_text("user", "part 2", "u1")]
        assert run_model("M.buildTurns(M.buildCards(events)).length", events=events) == 1

    def test_tool_results_never_start_turns(self):
        events = [ev_text("user", "q", "u1"), ev_res("orphan", T1)]
        assert run_model("M.buildTurns(M.buildCards(events)).length", events=events) == 1


class TestServerClientTurnAgreement:
    def test_same_turn_keys_on_a_mixed_fixture(self):
        def line(ltype, uuid, content, **extra):
            msg = {"role": "assistant" if ltype == "assistant" else "user", "content": content}
            msg.update(extra.pop("msg", {}))
            return {"type": ltype, "uuid": uuid, "timestamp": T0, "message": msg, **extra}

        usage = {"input_tokens": 1, "output_tokens": 1}
        turns = [
            line("assistant", "a0", [{"type": "text", "text": "pre"}], msg={"id": "m0", "model": "claude-opus-4-8", "usage": usage}),
            line("user", "u1", "first"),
            line("user", "meta", "<command-name>/x</command-name>", isMeta=True),
            line("assistant", "a1", [{"type": "tool_use", "id": "t", "name": "Bash", "input": {}}], msg={"id": "m1", "model": "claude-opus-4-8", "usage": usage}),
            line("user", "tr", [{"type": "tool_result", "tool_use_id": "t", "content": "ok"}]),
            line("user", "u2", [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]),
            line("assistant", "a2", [{"type": "text", "text": "done"}], msg={"id": "m2", "model": "claude-opus-4-8", "usage": usage}),
        ]
        server = [t["turn_key"] for t in _turn_costs(turns)]
        client = run_model("M.buildTurns(M.buildCards(events)).map(t => t.key)", events=_render_transcript(turns))
        assert server == client == ["_start", "u1", "u2"]


class TestWaterfall:
    def test_timed_mode_uses_duration_ms_then_ts_delta(self):
        events = [
            ev_text("user", "q", "u1", T0),
            ev_use("t1", T1), ev_res("t1", T4, duration_ms=500),
            ev_use("t2", T1), ev_res("t2", T3),
            ev_text("assistant", "a", "a1", T4),
        ]
        wf = run_model("M.computeWaterfall(M.buildCards(events))", events=events)
        assert wf["mode"] == "timed" and wf["totalMs"] == 4000
        rows = [(r["kind"], r["startMs"], r["durMs"], r["error"]) for r in wf["rows"]]
        assert rows == [
            ("user", 0, 0, False),
            ("tool", 1000, 500, False),
            ("tool", 1000, 2000, False),
            ("assistant", 3000, 1000, False),
        ]

    def test_sequence_mode_when_no_wall_time(self):
        events = [ev_text("user", "q", "u1", T0), ev_use("t1", T0), ev_res("t1", T0, is_error=True)]
        wf = run_model("M.computeWaterfall(M.buildCards(events))", events=events)
        assert wf["mode"] == "sequence" and wf["totalMs"] == 2
        assert [(r["startMs"], r["durMs"], r["error"]) for r in wf["rows"]] == [(0, 1, False), (1, 1, True)]

    def test_axis_ticks(self):
        assert run_model("M.axisTicks(4000)") == [0, 1000, 2000, 3000, 4000]


class TestToolRuns:
    def test_consecutive_tool_cards_group_and_count_errors(self):
        events = [
            ev_text("user", "q", "u1"),
            ev_use("a", T1), ev_res("a", T1, is_error=True),
            ev_use("b", T1), ev_res("b", T1),
            ev_text("assistant", "x", "a1"),
            ev_use("c", T1),
        ]
        segs = run_model("M.toolRuns(M.buildCards(events)).map(s => s.type === 'run' ? ['run', s.cards.length, s.errors] : ['card'])", events=events)
        assert segs == [["card"], ["run", 2, 1], ["card"], ["run", 1, 0]]


class TestClassifyContent:
    def test_json_object(self):
        assert run_model("M.classifyContent(t).type", t='{"a": 1}') == "json"

    def test_invalid_json_falls_through(self):
        assert run_model("M.classifyContent(t).type", t="{not json}") == "text"

    def test_csv_table_with_quotes(self):
        out = run_model("M.classifyContent(t)", t='name,amount\n"Acme, Inc",10\nBeta,20\n')
        assert out == {"type": "csv", "header": ["name", "amount"], "rows": [["Acme, Inc", "10"], ["Beta", "20"]], "total": 2}

    def test_tsv(self):
        assert run_model("M.classifyContent(t).type", t="a\tb\n1\t2") == "csv"

    def test_prose_with_commas_is_not_csv(self):
        t = "Well, I looked at it, and it works.\nThen, after that, I checked again."
        assert run_model("M.classifyContent(t).type", t=t) == "text"

    def test_markdown(self):
        assert run_model("M.classifyContent(t).type", t="## Done\n\n- one\n- two") == "markdown"

    def test_plain_text(self):
        assert run_model("M.classifyContent(t).type", t="0 rows affected") == "text"

    def test_oversized_is_text(self):
        out = run_model("M.classifyContent('#'.repeat(M.MAX_CLASSIFY + 1))")
        assert out == {"type": "text", "oversized": True}

    def test_non_string_is_text(self):
        assert run_model("M.classifyContent(null).type") == "text"

    def test_csv_capped_at_max_rows(self):
        t = "a,b\n" + "\n".join(f"{i},{i}" for i in range(250))
        out = run_model("(r => [r.rows.length, r.total])(M.classifyContent(t))", t=t)
        assert out == [200, 250]


class TestInputFields:
    def test_code_keys_long_strings_and_nested(self):
        fields = run_model(
            "M.inputFields(i)",
            i={"sql_query": "SELECT 1", "justification": "short", "note": "x" * 81, "opts": {"a": 1}, "n": 3},
        )
        assert [(f["key"], f["kind"]) for f in fields] == [
            ("sql_query", "code"), ("justification", "value"), ("note", "code"), ("opts", "json"), ("n", "value"),
        ]

    def test_non_object_input(self):
        assert run_model("M.inputFields(i)", i=[1, 2]) == [{"key": None, "kind": "json", "value": [1, 2]}]


class TestFormatters:
    def test_fmt(self):
        assert run_model("[M.fmtMs(450), M.fmtMs(12800), M.fmtMs(66000), M.fmtTokens(84621), M.fmtUsd(0.004), M.fmtUsd(3.456)]") == [
            "450ms", "12.8s", "1.1m", "84.6k", "<$0.01", "$3.46",
        ]


class TestInjectedLinesDoNotDistortTiming:
    """Claude Code stamps injected ``isMeta`` lines (a slash command typed a
    minute later) inside the turn they follow; counting their timestamp
    stretched a 10 s turn to a minute and flattened its waterfall."""

    def test_meta_card_excluded_from_wall_time_and_waterfall(self):
        events = [
            ev_text("user", "q", "u1", T0),
            ev_text("assistant", "a", "a1", T4),
            ev_text("user", "<command-name>/clear</command-name>", "m1", "2026-09-22T10:01:00.000Z", is_meta=True),
        ]
        turn = run_model("M.buildTurns(M.buildCards(events))[0]", events=events)
        assert turn["wallMs"] == 4000
        wf = run_model("M.computeWaterfall(M.buildCards(events))", events=events)
        assert wf["totalMs"] == 4000
        assert [r["kind"] for r in wf["rows"]] == ["user", "assistant"]


class TestReviewFixesModel:
    def test_conversation_text_is_never_a_table(self):
        """Two-line chat replies with commas pass any header heuristic;
        conversation text skips CSV detection altogether."""
        out = run_model(
            "[M.classifyContent(t, {csv: false}).type, M.classifyContent(t).type]",
            t="Done, pushed\nCI green, merging",
        )
        assert out[0] == "text"

    def test_huge_turn_does_not_overflow_the_stack(self):
        n = 150000
        out = run_model(
            "(() => { const ev = []; for (let i = 0; i < n; i++) ev.push({kind:'text', role:'assistant', text:'x', uuid:'a'+i, ts: new Date(Date.UTC(2026,0,1) + i).toISOString()});"
            " const cards = M.buildCards(ev); return [M.buildTurns(cards)[0].wallMs, M.computeWaterfall(cards).totalMs]; })()",
            n=n,
        )
        assert out == [n - 1, n - 1]


class TestWaterfallAxisCoversEveryBar:
    def test_duration_ms_longer_than_timestamp_gap_extends_the_axis(self):
        """A tool's measured duration can exceed its call->result timestamp
        gap; the axis must grow to fit the bar rather than let it overflow."""
        events = [
            ev_text("user", "q", "u1", T0),
            ev_use("t1", T1),
            ev_res("t1", "2026-09-22T10:00:02.000Z", duration_ms=3000),
        ]
        wf = run_model("M.computeWaterfall(M.buildCards(events))", events=events)
        assert wf["totalMs"] == 4000
        assert all(r["startMs"] + r["durMs"] <= wf["totalMs"] for r in wf["rows"])
