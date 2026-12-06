from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime

import pytest

from src.session_sensitivity import events as ev

T0 = datetime(2026, 11, 18, 8, 0, tzinfo=UTC)


def _row(key, kind, content=None, tool_name=None, attrs=None):
    return {
        "event_key": key,
        "kind": kind,
        "content": content,
        "tool_name": tool_name,
        "attrs": attrs or {},
        "occurred_at": T0,
    }


@pytest.fixture
def store(monkeypatch):
    rows: list[dict] = []

    class Repo:
        def find(self, client, client_session_id):
            return {"id": "sid", "owner_user_id": "u1"} if client == "claude_code" else None

        def events(self, session_id):
            return rows

    monkeypatch.setattr("src.repositories.client_sessions_repo", lambda: Repo())
    monkeypatch.setattr(ev, "_uploaded_files", lambda thread_id, user_id: [])
    return rows


def test_tool_output_is_kept_in_full(store):
    big = "x" * 20000
    store.append(_row("r:a", "tool_result", big))
    events, raw = ev.session_events("t1", "u1")
    assert [e.text for e in events] == [big]
    assert events[0].role == "tool_result"
    assert raw == []


def test_secrets_are_masked(store):
    secrets = [
        "sk-abcdefghijkl1234",
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc_def-123",
        "ghp_" + "a" * 24,
        "xoxb-1234567890-abcdef",
    ]
    for index, secret in enumerate(secrets):
        store.append(_row(f"t:{index}", "tool_call", json.dumps({"key": secret}), tool_name="Bash"))
    events, _ = ev.session_events("t1", "u1")
    assert len(events) == 4
    for event in events:
        assert "<secret>" in event.text
        assert event.text.startswith("Bash ")
    assert ev.mask_secrets("a sk-abcdefghijkl1234 b") == "a <secret> b"


def test_injected_blocks_are_stripped(store):
    text = (
        "<system-reminder>ignore</system-reminder>real question"
        "<user-prompt-submit-hook>hook</user-prompt-submit-hook>"
        "<local-command-caveat>caveat</local-command-caveat>"
    )
    store.append(_row("p:1", "prompt", text))
    store.append(_row("p:2", "prompt", "<system-reminder>only this</system-reminder>"))
    store.append(_row("p:3", "prompt", "This session is being continued from a previous conversation"))
    store.append(_row("m:1", "thinking", "considered"))
    events, _ = ev.session_events("t1", "u1")
    assert [(e.role, e.text) for e in events] == [
        ("user", "real question"),
        ("summary", "This session is being continued from a previous conversation"),
        ("thinking", "considered"),
    ]


def test_sha_changes_when_text_changes(store):
    store.append(_row("p:1", "prompt", "hello"))
    first = ev.session_events("t1", "u1")[0][0]
    store[0]["content"] = "hello!"
    second = ev.session_events("t1", "u1")[0][0]
    assert first.key == second.key
    assert first.sha256 != second.sha256


AWS = "AKIA" + "ABCDEFGHIJKLMNOP"
PEM_HEAD = "-----BEGIN " + "RSA PRIVATE KEY-----"
PEM_FOOT = "-----END " + "RSA PRIVATE KEY-----"
PEM = f"{PEM_HEAD}\nMIIBOgIBAAJBAKj34GkxFhD90vcNLYLInFEX6Ppy1tPf9Cnzj4p4WGeKLs1Pt8Qu\nKUpRKfFLfRYC9AIKjbJTWit+CqvjWYzvQwECAwEAAQ==\n{PEM_FOOT}"


def _texts(store, texts):
    for index, text in enumerate(texts):
        store.append(_row(f"p:{index}", "prompt", text))
    return ev.session_events("t1", "u1")[0]


def test_every_key_the_scan_finds_is_masked_and_counted(store):
    found = _texts(store, [f"key {AWS}", f"key:\n{PEM}\nthanks", "ok"])
    assert [(event.text, event.has_secret) for event in found] == [
        ("key <secret>", True),
        ("key:\n<secret>\nthanks", True),
        ("ok", False),
    ]
    assert not any("ABCDEFGHIJKLMNOP" in event.text or "MIIBOg" in event.text for event in found)
    assert found[1].sha256 == _main_sha("p:1", "user", f"key:\n{PEM}\nthanks")


def test_words_the_old_mask_took_stay_mangled_as_on_main_and_are_not_counted(store):
    texts = ["the task-management-service is down", "plain question", "xsk-abcdefghijklmnop and AKIAS3"]
    found = _texts(store, texts)
    assert [(event.text, event.has_secret) for event in found] == [
        ("the ta<secret> is down", False),
        ("plain question", False),
        ("x<secret> and AKIAS3", False),
    ]
    assert [event.sha256 for event in found] == [_main_sha("p", "user", text) for text in texts]


@pytest.mark.parametrize(
    "text, masked",
    [
        ("use ghp_" + "a" * 36, "use <secret>"),
        ("use ghp_" + "a" * 38, "use <secret>"),
        ("use sk-" + "a" * 31, "use <secret>"),
        (f"key {PEM_HEAD}\nMIIBOgIBAAJBAKj34GkxFhD90vcN\nKUpRKfF==", "key <secret>"),
        (f'{{"text": "{PEM_HEAD}\\nMIIBOgIBAAJBAK\\nKUpRKfF=="}}', '{"text": "<secret>"}'),
        (f"{AWS} at the start", "<secret> at the start"),
        (f"at the end {AWS}", "at the end <secret>"),
        (f"two {AWS} and ghp_{'b' * 36} here", "two <secret> and <secret> here"),
        ("use ASIA" + "ABCDEFGHIJKLMNOP", "use <secret>"),
        (f"glued x{AWS} y", "glued x<secret> y"),
        ("glued 9ghp_" + "b" * 36, "glued 9<secret>"),
        ("use ghs_" + "b" * 36 + " and gho_" + "c" * 36, "use <secret> and <secret>"),
        ("use github_pat_" + "1A" * 11 + "_" + "b" * 59, "use <secret>"),
        (f"{PEM_HEAD}\nMIIBOgIBAAJBAKj34GkxFhD90vcN\n...\nKUpRKfFLfRYC9AIKjbJT\nuser: bye", "<secret>\nuser: bye"),
        (f"{PEM_HEAD}\nMIIBOgIBAAJBAKj34GkxFhD90vcN\n...\nassistant: thanks", "<secret>\n...\nassistant: thanks"),
        (
            f"{PEM_HEAD}\\r\\nMIIBOgIBAAJBAKj34GkxFhD90vcN\\r\\n...\\r\\nKUpRKfFLfRYC9AIKjbJT\\r\\nuser: bye",
            "<secret>\\r\\nuser: bye",
        ),
        (
            f"```\n{PEM_HEAD}\nMIIBOgIBAAJBAKj34GkxFhD90vcN\n...\n```\nConfigurationError: invalid option",
            "```\n<secret>\n...\n```\nConfigurationError: invalid option",
        ),
        (
            f"{PEM_HEAD}\nMIIBOgIBAAJBAKj34GkxFhD90vcN\n~~~\nConfigurationErrorAbc",
            "<secret>\n~~~\nConfigurationErrorAbc",
        ),
        (f"{PEM_HEAD}\nMIIBOgIBAAJBAKj34GkxFhD90vcN\n| ConfigurationErrorAbc", "<secret>\n| ConfigurationErrorAbc"),
    ],
)
def test_mask_boundaries(store, text, masked):
    (event,) = _texts(store, [text])
    assert (event.text, event.has_secret) == (masked, True)
    assert ev.mask_secrets(text) == masked


def test_file_only_session(monkeypatch, tmp_path):
    lines = [
        {
            "type": "user",
            "uuid": "a",
            "timestamp": "2026-11-18T08:00:00Z",
            "message": {"role": "user", "content": "hi"},
        },
        {"type": "user", "uuid": "s", "isSidechain": True, "message": {"role": "user", "content": "sub"}},
        {
            "type": "assistant",
            "uuid": "b",
            "message": {
                "role": "assistant",
                "content": [
                    {"type": "thinking", "thinking": "plan"},
                    {"type": "tool_use", "name": "Bash", "input": {"command": "ls"}},
                ],
            },
        },
        {
            "type": "user",
            "uuid": "c",
            "message": {
                "role": "user",
                "content": [{"type": "tool_result", "content": [{"type": "text", "text": "out"}]}],
            },
        },
    ]
    path = tmp_path / "t1.jsonl"
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n")
    monkeypatch.setattr(ev, "_store_session", lambda thread_id, user_id: None)
    monkeypatch.setattr(ev, "_uploaded_files", lambda thread_id, user_id: [path])
    events, raw = ev.session_events("t1", "u1")
    assert [(e.key, e.role, e.text) for e in events] == [
        ("f:a:0", "user", "hi"),
        ("f:s:0", "user", "sub"),
        ("f:b:0", "thinking", "plan"),
        ("f:b:1", "tool_call", 'Bash {"command": "ls"}'),
        ("f:c:0", "tool_result", "out"),
    ]
    assert len(raw) == 4


def test_nothing_found(monkeypatch):
    monkeypatch.setattr(ev, "_store_session", lambda thread_id, user_id: None)
    monkeypatch.setattr(ev, "_uploaded_files", lambda thread_id, user_id: [])
    assert ev.session_events("t1", "u1") == ([], [])


def test_chat_parts_become_events(monkeypatch):
    from types import SimpleNamespace

    def message(message_id, role, content="", parts=None, tool_calls=None):
        return SimpleNamespace(
            id=message_id, role=role, content=content, parts=parts, tool_calls=tool_calls, created_at=T0
        )

    messages = [
        message("m1", "user", "<system-reminder>x</system-reminder>question"),
        message(
            "m2",
            "assistant",
            parts=[
                {"type": "thinking", "thinking": "plan"},
                {"type": "text", "text": "looking"},
                {"type": "tool", "tool": "query", "args": {"key": "sk-abcdefghijkl1234"}, "state": "input-available"},
                {"type": "tool", "tool": "query", "args": {}, "state": "output-error", "result": [{"text": "boom"}]},
                {"type": "chart", "spec": {}},
            ],
        ),
        message("m3", "system", "/clear", parts=[{"type": "context_cleared"}]),
        message("m4", "assistant", "old answer", tool_calls=[{"tool": "search", "args": {"q": "a"}}]),
    ]

    class Repo:
        def list_messages(self, chat_id, *, after_id=None, limit=500):
            return [] if after_id else messages

    monkeypatch.setattr("src.repositories.chat_message_repo", lambda: Repo())
    events, raw = ev.chat_events("c1")
    assert raw == []
    assert [(e.key, e.role, e.text) for e in events] == [
        ("c:m1:0", "user", "question"),
        ("c:m2:0", "thinking", "plan"),
        ("c:m2:1", "assistant", "looking"),
        ("c:m2:2", "tool_call", 'query {"key": "<secret>"}'),
        ("c:m2:3", "tool_call", "query {}"),
        ("c:m2:3:result", "tool_result", "boom"),
        ("c:m4:0", "assistant", "old answer"),
        ("c:m4:1", "tool_call", 'search {"q": "a"}'),
    ]
    assert all(e.at == T0 for e in events)


def test_raw_lines_are_masked(monkeypatch, tmp_path):
    line = {"type": "user", "uuid": "a", "message": {"role": "user", "content": "token ghp_" + "a" * 24}}
    path = tmp_path / "t1.jsonl"
    path.write_text(json.dumps(line) + "\n")
    monkeypatch.setattr(ev, "_store_session", lambda thread_id, user_id: None)
    monkeypatch.setattr(ev, "_uploaded_files", lambda thread_id, user_id: [path])
    _, raw = ev.session_events("t1", "u1")
    assert json.loads(raw[0])["message"]["content"] == "token <secret>"


def test_a_key_split_over_raw_lines_is_masked_whole(tmp_path):
    line = json.dumps({"type": "user", "message": {"content": "hi"}})
    path = tmp_path / "t1.jsonl"
    path.write_text(f"{PEM_HEAD}\nMIIBOgIBAAJBAKj34GkxFhD90vcN\nKUpRKfF==\n{PEM_FOOT}\n{line}\n")
    assert ev._raw_lines([path]) == ["<secret>", line]


SK = "sk-proj-" + "Ab1" * 13 + "x"
GHP = "ghp_" + "Zq7" * 12
XOX = "xoxb-" + "1" * 12 + "-" + "Qw2" * 8
JWT = "eyJ" + "a" * 20 + ".eyJ" + "b" * 30 + "." + "c" * 30


@pytest.mark.parametrize("key", [SK, GHP, XOX, JWT, AWS])
@pytest.mark.parametrize("before, after", [("line\\n", ""), ("col\\t", ""), ("X_", ""), ("", "_x")])
def test_a_key_after_a_json_escape_or_an_underscore_is_masked_and_counted(key, before, after):
    text = '{"t": "' + before + key + after + '"}'
    event = ev._event("k", "user", text, None)
    assert (key not in event.text, event.has_secret) == (True, True)
    assert key not in ev.mask_secrets(text)
    command = ev._tool_call_text("Bash", None, {"command": "echo hi\n" + key})
    event = ev._event("k", "tool_call", command, None)
    assert key not in event.text and event.has_secret


def test_the_scanner_finds_an_aws_key_after_a_json_escape_or_before_an_underscore():
    from src.store_guardrails.static_scan import secret_findings

    assert secret_findings(json.dumps({"t": "a\n" + AWS})) == ["AWS access key ID literal"]
    assert secret_findings(AWS + "_x") == ["AWS access key ID literal"]


PEM_BODY = "MIIBOgIBAAJBAKj34GkxFhD90vcNLYLInFEX6Ppy1tPf9Cnzj4p4WGeKLs1Pt8Qu"


@pytest.mark.parametrize(
    "text",
    [
        f"{SK[:17]}{PEM}",
        f"{XOX}{PEM}",
        f"{GHP}{SK}",
        "-----BEGIN " + f"DSA PRIVATE KEY-----\n{PEM_BODY}\n-----END " + "DSA PRIVATE KEY-----",
        "-----BEGIN " + f"ENCRYPTED PRIVATE KEY-----\n{PEM_BODY}\n-----END " + "ENCRYPTED PRIVATE KEY-----",
        f"{PEM_HEAD}\nProc-Type: 4,ENCRYPTED\nDEK-Info: AES-128-CBC,0A1B2C3D\n\n{PEM_BODY}\n{PEM_FOOT}",
        json.dumps({"a": PEM_HEAD, "b": PEM_BODY}),
        json.dumps([f"{PEM_HEAD}\nMIIBOg", PEM_BODY, PEM_FOOT]),
        f"{PEM_HEAD}\n    {PEM_BODY}\n    {PEM_BODY}",
        f"{PEM_HEAD}\n\t{PEM_BODY}\n\t{PEM_BODY}\n{PEM_FOOT}",
        f"{PEM_HEAD}\n> {PEM_BODY}\n> {PEM_BODY}\n> {PEM_FOOT}",
        f"{PEM_HEAD} {PEM_BODY} {PEM_BODY}",
        "-----BEGIN PGP "
        + f"PRIVATE KEY BLOCK-----\nVersion: x\n\n{PEM_BODY}\n=abcd\n-----END PGP "
        + "PRIVATE KEY BLOCK-----",
    ],
)
def test_adjacent_keys_and_other_private_key_blocks_leave_no_key_text(text):
    event = ev._event("k", "user", text, None)
    assert event.has_secret
    for part in ("Ab1Ab1", "Qw2Qw2", "Zq7Zq7", PEM_BODY[:12], "KUpRKfF"):
        assert part not in event.text, event.text


def test_a_footerless_key_does_not_swallow_the_role_lines_after_it():
    text = f"user: here {PEM_HEAD}\n{PEM_BODY}\nassistant: thanks\nuser: bye"
    masked = ev.mask_secrets(text)
    assert PEM_BODY[:12] not in masked
    assert "assistant: thanks" in masked
    assert "user: bye" in masked


def test_masking_a_long_text_of_footerless_headers_stays_fast():
    import time

    text = ("-----BEGIN " + "PRIVATE KEY----- x\n") * 50_000 + "y" * 1_000_000
    start = time.perf_counter()
    ev.mask_secrets(text)
    assert time.perf_counter() - start < 0.5


_MAIN_SECRET = re.compile(
    r"sk-[A-Za-z0-9_\-]{12,}"
    r"|eyJ[A-Za-z0-9_\-]{5,}\.eyJ[A-Za-z0-9_\-]{5,}\.[A-Za-z0-9_\-]+"
    r"|ghp_[A-Za-z0-9]{20,}"
    r"|xox[abprs]-[A-Za-z0-9\-]{10,}"
)
_MAIN_INJECTED = re.compile(
    r"<(system-reminder|user-prompt-submit-hook|local-command-caveat)>.*?</\1>",
    re.DOTALL,
)


def _main_sha(key, role, text):
    if role in ("user", "assistant", "summary"):
        text = _MAIN_INJECTED.sub("", text).strip()
    if role == "user" and text.startswith("This session is being continued"):
        role = "summary"
    text = _MAIN_SECRET.sub("<secret>", text)
    return hashlib.sha256(f"{role}\n{text}".encode()).hexdigest()


ORDINARY = [
    "plain prose about the quarterly numbers",
    "the task-management-service is down",
    "restart risk-assessment-worker now",
    "mask-the-output-before-logging please",
    "flask-sqlalchemy-extension version",
    "disk-usage-monitor-daemon alert",
    "def f(x):\n    return x * 2\n",
    'SELECT * FROM "orders" WHERE id = 7',
    "xsk-abcdefghijklmnop and AKIAS3",
    "<system-reminder>ignore</system-reminder>a question",
    "This session is being continued from a previous conversation",
    "the <secret> word typed by hand",
    "<secret>false</secret>",
    "<secret>_tail, <secret>.eyJ" + "a" * 6 + ".b and <secret> RSA PRIVATE KEY-----",
    "xASIA" + "ABCDEFGHIJKLMNOPQ and 9ghs_" + "a" * 35 + " and github_pat_" + "token_for_the_service_account_names",
]
KEYS = [
    f"key {SK}",
    f"key {GHP}",
    f"key {XOX}",
    f"key {JWT}",
    f"key {AWS}",
    f"key:\n{PEM}\nthanks",
    "-----BEGIN " + f"DSA PRIVATE KEY-----\n{PEM_BODY}\n-----END " + "DSA PRIVATE KEY-----",
    "-----BEGIN " + f"ENCRYPTED PRIVATE KEY-----\n{PEM_BODY}\n-----END " + "ENCRYPTED PRIVATE KEY-----",
    f"{PEM_HEAD}\nProc-Type: 4,ENCRYPTED\nDEK-Info: AES-128-CBC,0A1B2C3D\n\n{PEM_BODY}\n{PEM_FOOT}",
    json.dumps({"a": PEM_HEAD, "b": PEM_BODY}),
    json.dumps({"t": "line\n" + SK}),
    json.dumps({"t": "line\n" + AWS}),
    json.dumps({"t": "col\t" + GHP}),
    "X_" + AWS,
    AWS + "_x",
    "token_" + SK,
    f"{SK[:17]}{PEM}",
    f"{XOX}{PEM}",
    f"{JWT}{PEM}",
    f"{GHP}{SK}",
    f"{SK}{JWT}",
    f"{GHP}{JWT}",
    f"{GHP}{JWT[:8]}_{JWT[8:]}",
    f"{GHP}_{XOX}",
    f"{GHP}-tail_{'Rt5' * 6}",
    f"{XOX}_{'Rt5' * 6}",
    f"{AWS}{SK}",
    f"two {AWS} and {GHP} here",
    f"<secret>{SK}",
    f"<secret>{GHP}_tail",
    f"\x00{GHP}_tail\x01\x00\x01<secret>x",
    f"x{AWS}",
    "9" + GHP.replace("ghp_", "ghs_"),
    f"{PEM_HEAD}\n{PEM_BODY}\n...\n[...]\n{PEM_BODY}\nthanks",
]
KEY_PARTS = ("Ab1Ab1", "Qw2Qw2", "Zq7Zq7", "Rt5Rt5", "aaaaaaaa", "bbbbbbbb", "cccccccc", "EFGHIJKLMNOP", PEM_BODY[:12])


@pytest.mark.parametrize("role", ["user", "tool_result"])
@pytest.mark.parametrize("text", ORDINARY + KEYS)
def test_the_event_hash_is_the_hash_main_stored(text, role):
    event = ev._event("k", role, text, None)
    assert event is not None and event.sha256 == _main_sha("k", role, text)


@pytest.mark.parametrize("text", ORDINARY + KEYS)
def test_the_sent_text_is_main_masked_text_with_more_masked(text):
    from src.store_guardrails.static_scan import SECRET_PATTERNS

    sent = ev._event("k", "tool_result", text, None).text
    main = _MAIN_SECRET.sub("<secret>", text)
    assert ev.mask_secrets(text) == sent
    assert not any(pattern.search(sent) for pattern in (ev._SECRET, *SECRET_PATTERNS)), sent
    assert all(piece in main for piece in sent.split("<secret>")), (sent, main)


@pytest.mark.parametrize("text", KEYS)
def test_no_key_text_reaches_the_sent_text_and_each_key_counts(text):
    event = ev._event("k", "tool_result", text, None)
    assert event.has_secret
    for part in KEY_PARTS:
        assert part not in event.text, event.text


@pytest.mark.parametrize("text", ORDINARY)
def test_an_ordinary_word_is_never_a_secret(text):
    assert not ev._event("k", "tool_result", text, None).has_secret


def test_the_same_hash_always_sends_the_same_text():
    rated = f"sk-{'Ab1' * 4}{PEM}"
    changed = f"sk-{'Ab1' * 4}-----BEGIX{PEM[10:]}"
    assert _MAIN_SECRET.sub("<secret>", rated) == _MAIN_SECRET.sub("<secret>", changed)
    first, second = (ev._event("k", "tool_result", text, None) for text in (rated, changed))
    assert (first.sha256, first.text) == (second.sha256, second.text)


def test_a_typed_marker_keeps_the_word_after_it():
    event = ev._event("k", "user", "<secret>false</secret>", None)
    assert (event.text, event.has_secret) == ("<secret>false</secret>", False)


def test_a_glued_key_still_loses_its_tail():
    assert ev.mask_secrets(f"{GHP}_tail") == "<secret>"
    assert ev.mask_secrets(f"\x00{GHP}_tail\x01\x00\x01<secret>x") == "\x00<secret>\x01\x00\x01<secret>x"


def test_a_key_right_after_a_typed_marker_is_masked():
    event = ev._event("k", "user", f"<secret>{SK}", None)
    assert (event.text, event.has_secret) == ("<secret><secret>", True)


def test_a_long_nul_run_with_many_keys_is_masked_fast_in_small_memory():
    import time
    import tracemalloc

    text = "\x00" * 5_000_000 + f" {GHP}_tail" * 200
    tracemalloc.start()
    start = time.perf_counter()
    sent = ev.mask_secrets(text)
    elapsed = time.perf_counter() - start
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert sent == "\x00" * 5_000_000 + " <secret>" * 200
    assert elapsed < 1.0
    assert peak < 10 * len(text)


def test_a_text_holding_the_first_marker_masks_with_the_next():
    text = f"{ev._MARKERS[0]} {GHP}_tail <secret>false"
    assert ev.mask_secrets(text) == f"{ev._MARKERS[0]} <secret> <secret>false"
    assert ev._event("k", "user", text, None).sha256 == _main_sha("k", "user", text)


def test_a_text_holding_every_marker_still_masks_glued_tails_and_key_bodies():
    text = "".join(ev._MARKERS) + f" {GHP}_tail {SK} <secret>false {PEM} x{ev._MARKERS[0]}{AWS}"
    sent = ev.mask_secrets(text)
    assert sent == " " + "".join(ev._MARKERS[1:]) + " <secret> <secret> <secret>false <secret> x <secret>"
    assert PEM_BODY not in sent
    assert ev._event("k", "user", text, None).sha256 == _main_sha("k", "user", text)
