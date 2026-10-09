from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

REQUEST_LIMIT_CHARS = 9000

PINNED_PREAMBLE = (
    "The conversation was just compacted while you were answering. The user's request for this answer, "
    "verbatim, is below. Keep following it exactly: every step it asks for, the output format it names and "
    "any values it gives. Finish the work in this answer, and if you cannot, say plainly what is left and why."
)


def store_path(session_id: object, directory: Path | None = None) -> Path:
    raw = session_id if isinstance(session_id, str) else ""
    safe = "".join(c for c in raw if c.isalnum() or c in "-_")[:128] or "session"
    return (directory or Path(tempfile.gettempdir())) / f"agnes-turn-request-{safe}.txt"


def pinned_context(request: str) -> str:
    text = request.strip()
    if len(text) > REQUEST_LIMIT_CHARS:
        text = text[:REQUEST_LIMIT_CHARS] + "\n[... the rest of the request was cut to fit; it is in the summary above]"
    return f"{PINNED_PREAMBLE}\n\n<user-request>\n{text}\n</user-request>"


def handle(payload: object, directory: Path | None = None) -> str | None:
    if not isinstance(payload, dict):
        return None
    store = store_path(payload.get("session_id"), directory)
    event = payload.get("hook_event_name")
    if event == "UserPromptSubmit":
        prompt = payload.get("prompt")
        if isinstance(prompt, str) and prompt.strip():
            store.write_text(prompt, encoding="utf-8")
        return None
    if event == "SessionStart" and payload.get("source") == "compact":
        try:
            request = store.read_text(encoding="utf-8")
        except OSError:
            return None
        if not request.strip():
            return None
        return json.dumps(
            {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": pinned_context(request)}}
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
