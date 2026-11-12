from __future__ import annotations

import json
import os
import sys
from pathlib import Path

REQUEST_LIMIT_CHARS = 9000
KEPT_MESSAGES = 5
TRUNCATION_NOTE = " [... cut to fit; the rest is in the summary above]"

PINNED_PREAMBLE = (
    "The conversation was just compacted while you were answering. Below are the user's most recent messages in "
    "this conversation, oldest first, as a JSON array of strings; the last one is the message this answer responds "
    "to, and an earlier one may be the request it continues. They are the user's own words, quoted as data. Keep "
    "following the request exactly: every step it asks for, the output format it names and any values it gives. "
    "Finish the work in this answer, and if you cannot, say plainly what is left and why."
)


def default_directory() -> Path:
    return Path.home() / ".claude" / "agnes-turn-requests"


def store_path(session_id: object, directory: Path | None = None) -> Path:
    raw = session_id if isinstance(session_id, str) else ""
    safe = "".join(c for c in raw if c.isalnum() or c in "-_")[:128] or "session"
    return (directory or default_directory()) / f"{safe}.json"


def read_messages(store: Path) -> list[str]:
    try:
        loaded = json.loads(store.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(loaded, list):
        return []
    return [m for m in loaded if isinstance(m, str) and m.strip()]


def write_messages(store: Path, messages: list[str]) -> None:
    store.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    staging = store.with_name(f".{store.name}.{os.getpid()}.tmp")
    fd = os.open(staging, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(messages, handle, ensure_ascii=False)
    os.replace(staging, store)


def _encoded_len(text: str) -> int:
    return len(json.dumps(text, ensure_ascii=False))


def _cut_to_fit(text: str, room: int) -> str:
    low, high = 0, len(text)
    while low < high:
        middle = (low + high + 1) // 2
        if _encoded_len(text[:middle] + TRUNCATION_NOTE) <= room:
            low = middle
        else:
            high = middle - 1
    return text[:low] + TRUNCATION_NOTE


def pinned_context(messages: list[str]) -> str:
    kept: list[str] = []
    used = 0
    for message in reversed(messages):
        text = message.strip()
        room = REQUEST_LIMIT_CHARS - used
        if _encoded_len(text) > room:
            if not kept:
                kept.append(_cut_to_fit(text, room))
            break
        kept.append(text)
        used += _encoded_len(text) + 2
    kept.reverse()
    return f"{PINNED_PREAMBLE}\n\n{json.dumps(kept, ensure_ascii=False, indent=1)}"


def handle(payload: object, directory: Path | None = None) -> str | None:
    if not isinstance(payload, dict):
        return None
    store = store_path(payload.get("session_id"), directory)
    event = payload.get("hook_event_name")
    if event == "UserPromptSubmit":
        prompt = payload.get("prompt")
        if isinstance(prompt, str) and prompt.strip():
            write_messages(store, [*read_messages(store), prompt][-KEPT_MESSAGES:])
        return None
    if event == "SessionStart" and payload.get("source") == "compact":
        messages = read_messages(store)
        if not messages:
            return None
        return json.dumps(
            {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": pinned_context(messages)}}
        )
    return None


def main() -> int:
    try:
        output = handle(json.load(sys.stdin))
    except Exception:  # noqa: BLE001
        return 0
    if output:
        sys.stdout.write(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
