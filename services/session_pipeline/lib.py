"""Pure utilities used by the runner and individual processors. No DB, no
side effects beyond logging."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from pathlib import Path

logger = logging.getLogger(__name__)


def _maybe_convert(turns: list[dict]) -> list[dict]:
    if not turns:
        return turns
    from services.session_pipeline import codex_rollout

    if not codex_rollout.is_codex_rollout(turns[0]):
        return turns
    try:
        return codex_rollout.convert(turns)
    except Exception:  # noqa: BLE001
        logger.warning("Codex rollout could not be converted; reading it as an empty session", exc_info=True)
        return []


def parse_jsonl(path: Path) -> list[dict]:
    """Parse a Claude Code session jsonl into a list of event dicts.

    Malformed lines are logged and skipped — a single corrupt row mustn't
    abort processing of the rest of the session. Lifted verbatim from the
    pre-refactor verification_detector.detector.parse_session so the
    behavior is identical.

    STREAMS, and must keep streaming: this is the shared path for uploaded
    CLI session transcripts (``services/session_processors/usage.py`` and
    ``verification.py``, three call sites), which run per session per
    processor tick and can be tens of MB. Iterating the file holds one
    encoded line at a time; a ``read()`` + split would hold the whole
    source AND a list of every line alongside the decoded result. It
    deliberately does NOT delegate to :func:`parse_jsonl_text` — sharing
    six lines is not worth buffering those files, and making it delegate
    was a real regression on this path (review finding on #2442).
    """
    turns: list[dict] = []
    with open(path) as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    turns.append(json.loads(line))
                except json.JSONDecodeError:
                    logger.warning("Skipping malformed JSONL line in %s", path)
    return _maybe_convert(turns)


def thread_id_of(turns: list[dict]) -> str | None:
    return next((str(t["sessionId"]) for t in turns if isinstance(t, dict) and t.get("sessionId")), None)


def parse_jsonl_text(text: str, *, source: object = "<text>") -> list[dict]:
    """:func:`parse_jsonl` for a caller that ALREADY holds the bytes, and
    only for such a caller — see that function on why it does not delegate
    here.

    Exists so a reader that must reason about the exact content it parsed —
    the admin transcript route, which repeats a freshness verdict made
    about one specific generation of the file — can hash and parse ONE read
    instead of opening the file twice and hoping nothing replaced it in
    between. Same parser, same skip-a-malformed-line behavior; *source*
    only names the origin in that warning.

    Splits on ``"\n"`` and NOT ``str.splitlines()``, which also breaks on
    U+2028, U+2029, \v, \f and friends. JSON permits those raw inside a
    quoted string, so a record containing one would be split into two
    invalid fragments and dropped entirely — where the file iterator
    :func:`parse_jsonl` uses breaks only on real newlines. ``strip()``
    still takes the ``\r`` off CRLF input.
    """
    turns: list[dict] = []
    for line in text.split("\n"):
        line = line.strip()
        if line:
            try:
                turns.append(json.loads(line))
            except json.JSONDecodeError:
                logger.warning("Skipping malformed JSONL line in %s", source)
    return _maybe_convert(turns)


def compute_file_hash(path: Path) -> str:
    """MD5 of the file content. Used to invalidate session_processor_state
    rows when a jsonl grows (Claude Code appending to an active session)."""
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


#: Record ``type``s that carry conversation. Everything else in a Claude Code
#: session jsonl is bookkeeping — ``attachment``, ``custom-title``,
#: ``last-prompt``, ``queue-operation``, ``bridge-session``, ``agent-name``,
#: ``summary``, ``file-history-snapshot`` … — and a reader that wants the
#: conversation must drop it rather than enumerate it.
CONVERSATION_TURN_TYPES = frozenset({"user", "assistant"})

HUMAN_ROLE = "user"
PEER_ROLE = "other_session"

PEER_PROMPT_PREFIXES = (
    "<cross-session-message",
    "<agent-message",
    "<teammate-message",
    "Background (from the session that started this one)",
    "Another Claude session sent a message",
)
INJECTED_PROMPT_PREFIXES = (
    "<task-notification",
    "<ta<secret>>",
    "<local-command-stdout>",
    "<local-command-stderr>",
    "<local-command-caveat>",
    "<bash-stdout>",
    "<bash-stderr>",
    "<ci-monitor-event",
    "<side-sessions-event",
    "<scheduled-task",
    "<environment_context>",
    "<user_instructions>",
    "<recommended_plugins>",
    "<turn_aborted>",
    "# AGENTS.md instructions",
    "[Request interrupted by user",
    "[not shown",
    "This session is being continued from a previous conversation",
    "Base directory for this skill",
    "Caveat: the messages below",
    "Caveat: The messages below",
)
SYSTEM_BLOCKS = re.compile(r"<(system-reminder|local-command-[a-z]+)>.*?</\1>", re.DOTALL)
PEER_WRAPPER = re.compile(r"</?(?:cross-session-message|agent-message|teammate-message)\b[^>]*>")


def _without_system_blocks(text: str) -> str:
    parts = text.split("```")
    return "```".join(SYSTEM_BLOCKS.sub("", part) if index % 2 == 0 else part for index, part in enumerate(parts))


def prompt_author(text: str, *, origin_kind: object = None, is_meta: bool = False) -> tuple[str, str] | None:
    text = _without_system_blocks(text).strip()
    if origin_kind == "peer" or text.startswith(PEER_PROMPT_PREFIXES):
        body = PEER_WRAPPER.sub("", text).strip()
        return (PEER_ROLE, body) if body else None
    if is_meta or not text or text.startswith(INJECTED_PROMPT_PREFIXES):
        return None
    if origin_kind not in (None, "human"):
        return None
    return HUMAN_ROLE, text


def flatten_text_content(content: object) -> str:
    """The plain text of a message ``content`` field.

    A message's content is either a bare string or a list of typed blocks.
    Only ``text`` blocks are returned: ``tool_use`` inputs and ``tool_result``
    outputs are the machine's traffic, not what a person said, and a reader
    that folds them into the speaker's words both floods its own budget and
    misattributes query output to the analyst.

    Returns a string for EVERY input and never raises. Session jsonl reaches
    this function straight out of ``json.loads`` with no schema validation —
    an uploaded transcript may hold ``{"type": "text", "text": 42}`` — and a
    raise here would not merely lose a turn: ``run_processor`` leaves a
    session that raised unmarked, so one malformed block anywhere in a file
    would make that file fail again on every scheduler tick, forever. A block
    that is not a string is dropped; whatever else the record holds still
    reaches the caller.
    """
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                text = block.get("text")
                if isinstance(text, str):
                    parts.append(text)
        return "\n".join(p for p in parts if p)
    return ""


def conversation_turns(records: list[dict]) -> list[dict]:
    """``[{"role": …, "text": …}]`` — the human-readable conversation inside a
    session jsonl, in order, with everything else dropped.

    Handles the two shapes this repo actually produces, plus the flat one:

    * ``{"type": "user"|"assistant", "message": {"role", "content"}}`` — what
      Claude Code writes (copied verbatim by ``services/session_collector``)
      and what ``app/chat/session_export.py`` mimics for a web-chat session.
    * ``{"role", "content"}`` — a flat record with no ``type``, tolerated so a
      transcript from some other producer is not silently blanked.

    A record whose ``type`` is present but not conversational is dropped even
    when it happens to carry a top-level ``content`` (``queue-operation``
    does), and a turn whose text is empty after flattening is dropped too — a
    tool-result-only turn has nothing for a reader of the conversation.
    """
    turns: list[dict] = []
    for record in records:
        if not isinstance(record, dict):
            continue
        record_type = record.get("type")
        if record_type is not None and record_type not in CONVERSATION_TURN_TYPES:
            continue

        message = record.get("message")
        if isinstance(message, dict):
            role = message.get("role") or record_type or "unknown"
            content = message.get("content")
        else:
            role = record.get("role") or record_type or "unknown"
            content = record.get("content")

        text = flatten_text_content(content).strip()
        if not text:
            continue
        turns.append({"role": str(role), "text": text})
    return turns
