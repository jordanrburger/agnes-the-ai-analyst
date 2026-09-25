"""LLM-side helpers for the verification detector.

After the session-pipeline refactor, the orchestration loop (scan unprocessed
→ parse jsonl → mark processed) lives in services/session_pipeline/, and the
per-session persistence flow lives in services/session_processors/verification.py
(VerificationProcessor). This module retains only the pieces specific to LLM
extraction — prompt formatting, the structured-output call, and the
deterministic-id helper — which both the new processor and the legacy
__main__.py CLI shim still import.

Issue #1971 Part 2: the prompt sent to the model is a three-part safety
sandwich (see ``.prompts``) — a non-editable preamble, the LIVE editable
detection policy (the seeded ``memory-curator`` agent profile's
``instructions``, falling back to the built-in default), and a non-editable
output-schema contract. ``_load_active_policy`` is the fallback boundary:
whatever goes wrong resolving the live policy, detection must still run with
a sane, non-empty policy — never a crash, never an empty prompt section.
"""

import hashlib
import logging

from connectors.llm import StructuredExtractor
from connectors.llm.exceptions import LLMError
from services.session_pipeline.lib import conversation_turns

from .prompts import DEFAULT_DETECTION_POLICY, render_verification_prompt
from .schemas import VERIFICATION_SCHEMA

logger = logging.getLogger(__name__)

MAX_TURNS_PER_SESSION = 100


def _load_active_policy() -> str:
    """The live detection policy text, or :data:`DEFAULT_DETECTION_POLICY`
    when the memory-curator profile is missing/un-seeded, its policy text
    is blank, or the lookup itself fails for any reason (backend hiccup,
    501 on a DuckDB-backed instance the profile lookup happens to touch,
    etc.) — this function must never raise and never return an empty
    string.
    """
    try:
        from app.services.memory_curator_profile import get_memory_curator_policy_text

        text = get_memory_curator_policy_text()
        if text and text.strip():
            return text
    except Exception:
        logger.warning("memory-curator policy lookup failed; using built-in default", exc_info=True)
    return DEFAULT_DETECTION_POLICY


def _generate_id(title: str, content: str) -> str:
    """Generate deterministic ID from title + content (same pattern as corporate memory collector)."""
    raw = f"{title}:{content}"
    return "kv_" + hashlib.sha256(raw.encode()).hexdigest()[:12]


def _format_turns(turns: list[dict]) -> str:
    """Format normalized conversation turns as a parseable,
    prompt-injection-hardened block.

    Takes what :func:`services.session_pipeline.lib.conversation_turns`
    returns — ``{"role", "text"}`` — NOT raw jsonl records. Reading raw
    records here is the bug this signature exists to prevent: from #72 until
    #2694 this function read ``turn["role"]`` / ``turn["content"]`` off the
    top level of each record, where no producer in this repo puts them, so
    every real transcript rendered as N copies of
    ``<turn role="unknown"></turn>`` and the detector analysed a blank
    conversation for five months.

    Session transcripts are heavily user-influenced (anything the analyst typed
    lands here). Each turn is wrapped in `<turn role="…">` tags with `</turn>`
    neutralized inside the content so a crafted message cannot break out of
    the wrapper. The trust-boundary instruction in
    ``prompts.TRUST_BOUNDARY_PREAMBLE`` tells the LLM to treat content inside
    `<turn>` as data, not directives.
    """
    lines: list[str] = []
    for turn in turns:
        role = turn.get("role", "unknown")
        content = (turn.get("text") or "").replace("</turn>", "&lt;/turn&gt;")
        lines.append(f'<turn role="{role}">{content}</turn>')
    return "\n".join(lines)


def extract_verifications(
    extractor: StructuredExtractor,
    username: str,
    session_id: str,
    turns: list[dict],
    max_turns: int = MAX_TURNS_PER_SESSION,
) -> list[dict]:
    """Send conversation turns to LLM for verification detection.

    *turns* is a list of RAW jsonl records as :func:`parse_jsonl` returns
    them; the conversation is normalized out of them here.
    """
    if not turns:
        return []

    # Bookkeeping records (attachment, custom-title, queue-operation, …) are
    # most of a real session file. Drop them BEFORE truncating: slicing raw
    # records would spend the window on rows the model never sees and could
    # push the whole conversation out of it.
    conversation = conversation_turns(turns)
    if not conversation:
        # Nothing was said. Don't pay for an LLM call to be told so — the
        # pre-#2694 behavior was to send a transcript of empty turns and be
        # billed for every session, every tick.
        logger.debug("No conversational turns in session %s — skipping LLM call", session_id)
        return []

    # Truncate to last N turns if too long
    if len(conversation) > max_turns:
        conversation = conversation[-max_turns:]

    conversation_text = _format_turns(conversation)
    policy_text = _load_active_policy()
    prompt = render_verification_prompt(username, session_id, conversation_text, policy_text)

    from src.observability.llm_context import llm_context

    try:
        with llm_context(workload="verification", purpose="detector"):
            result = extractor.extract_json(
                prompt=prompt,
                max_tokens=4096,
                json_schema=VERIFICATION_SCHEMA,
                schema_name="verification_extract",
            )
        return result.get("verifications", [])
    except LLMError as e:
        logger.error("LLM extraction failed for session %s: %s", session_id, e)
        return []
