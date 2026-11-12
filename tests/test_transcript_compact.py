import json

from cli.lib.transcript_compact import compact_to_fit

USAGE = {"input_tokens": 12, "output_tokens": 3400, "cache_read_input_tokens": 99999, "service_tier": "standard"}


def _line(text: str, result: str = "", **extra) -> bytes:
    entry = {
        "type": "assistant",
        "uuid": "11111111-2222-3333-4444-555555555555",
        "parentUuid": "99999999-2222-3333-4444-555555555555",
        "sessionId": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        "timestamp": "2026-10-13T08:00:00.123Z",
        "message": {
            "id": "msg_01",
            "model": "claude-example-1",
            "usage": USAGE,
            "content": [{"type": "text", "text": text}, {"type": "tool_result", "content": [{"text": result}]}],
        },
        "isSidechain": False,
        "costUSD": 0.0123,
        **extra,
    }
    return json.dumps(entry).encode()


def _structure(node):
    if isinstance(node, dict):
        return {k: _structure(v) for k, v in node.items()}
    if isinstance(node, list):
        return [_structure(v) for v in node]
    return type(node).__name__


def test_compaction_cuts_long_strings_and_keeps_everything_else():
    original = [_line("a" * 9000, "b" * 5000), _line("short", "tiny")]
    payload = b"\n".join(original) + b"\n"

    assert len(payload) > 12_000
    compacted = compact_to_fit(payload, 12_000)

    assert compacted is not None and len(compacted) <= 12_000
    lines = compacted.split(b"\n")
    assert lines[-1] == b"" and lines[1] == original[1]
    before, after = json.loads(original[0]), json.loads(lines[0])
    assert _structure(after) == _structure(before)
    assert after["message"]["usage"] == USAGE
    for key in ("type", "uuid", "parentUuid", "sessionId", "timestamp", "isSidechain", "costUSD"):
        assert after[key] == before[key]
    assert after["message"]["id"] == "msg_01" and after["message"]["model"] == "claude-example-1"
    text = after["message"]["content"][0]["text"]
    assert text.startswith("a" * 4000) and text.endswith("[5000 characters removed]")
    assert after["message"]["content"][1]["content"][0]["text"].endswith("[1000 characters removed]")


def test_compaction_steps_down_until_it_fits_and_gives_up_when_it_cannot():
    payload = b"\n".join(_line("x" * 3000) for _ in range(40))

    limits = []
    for budget in (70_000, 35_000):
        compacted = compact_to_fit(payload, budget)
        assert compacted is not None and len(compacted) <= budget
        limits.append(json.loads(compacted.split(b"\n")[0])["message"]["content"][0]["text"].count("x"))
    assert limits == [1000, 250]

    assert compact_to_fit(payload, 1000) is None
    assert compact_to_fit(b"not json at all\n" + b"{broken", 5) is None
