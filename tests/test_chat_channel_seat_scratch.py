import asyncio
from unittest.mock import patch

from app.chat.channel_seat import ChannelBufferSink


def _answer(segments, content, *, on):
    async def _run():
        sink = ChannelBufferSink("t")
        with patch("app.chat.channel_seat.scratch_filter_enabled", return_value=on):
            for text in segments:
                await sink.send_json({"type": "token", "text": text})
                await sink.send_json({"type": "tool_call"})
            await sink.send_json({"type": "assistant_message", "content": content})
        return sink.answer

    return asyncio.run(_run())


def test_a_short_substantive_sentence_before_a_tool_call_is_delivered():
    content = "Revenue was $10m.\n\nProfit was $2m."
    assert _answer(["Revenue was $10m."], content, on=True) == content
    assert _answer(["Revenue was $10m."], content, on=False) == content


def test_a_lead_in_note_is_dropped_only_while_the_switch_is_on():
    content = "Let me check the numbers.\n\nProfit was $2m."
    assert _answer(["Let me check the numbers."], content, on=True) == "Profit was $2m."
    assert _answer(["Let me check the numbers."], content, on=False) == content


def test_a_participle_sentence_is_not_a_lead_in_note():
    content = "Running costs fell 20%.\n\nProfit was $2m."
    assert _answer(["Running costs fell 20%."], content, on=True) == content


def test_a_lead_in_with_a_comma_opener_is_dropped():
    content = "First, I will check revenue.\n\nRevenue was $10m."
    assert _answer(["First, I will check revenue."], content, on=True) == "Revenue was $10m."


def test_content_is_delivered_verbatim_while_the_switch_is_off():
    content = "    SELECT 1;\n"
    assert _answer([], content, on=False) == content
    assert _answer(["Let me check."], content, on=False) == content
