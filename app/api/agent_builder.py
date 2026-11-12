"""Agent Builder assistant — turn a description into agent configuration.

``POST /api/agents/{agent_id}/builder/turn`` takes what the owner just typed
plus the conversation so far, and returns (a) a prose reply and (b) a
**config patch** that has already been applied to the agent. The ``/agents``
builder renders the reply in its Create pane and re-renders the Configuration
panel from the returned agent row, which is how a conversation fills the form
without the owner typing into it.

Design notes
------------

**Stateless turns.** The transcript lives in the page and is replayed on each
call; the server keeps no conversation state, so this needed no schema change
(A3: new app-state would be Postgres-only, and a chat log is not worth a
table until drafts need to survive a reload).

**One LLM call per turn**, through the existing ``connectors.llm`` structured
extractor — the same seam corporate memory and knowledge digests use. There
is no sandbox and no tool loop: what the agent may be grounded in is handed
to the model as a candidate list, and it picks ids from that list.

**The engine path.** The page prefers a real chat session on the turn engine
(profile ``agent-builder``, ``app/chat/profiles.py``): ``engine_context``
renders this same candidate list, the draft and the open slots into the
session's ``CLAUDE.md`` under the OWNER's rights, the reply streams over the
ordinary WebSocket, and ``POST /api/agents/{agent_id}/builder/engine-reply``
parses the fenced ``builder_patch`` trailer through the same sanitizer into
the same envelope — without writing. The one-shot turn above is what the page
falls back to when no session can be opened (chat disabled, no chat grant).
Design: ``docs/superpowers/specs/2026-09-21-agent-builder-on-engine-design.md``.

**The model's output is untrusted.** ``_sanitize_patch`` is the trust
boundary: unknown keys are dropped, ids not present in the candidate lists
are dropped, tone must be one of the four the UI offers, surfaces must be
known keys with boolean values, and the survivors are re-validated by
``UpdateAgentRequest`` (which enforces the column lengths) before anything is
written. The patch is then applied through the ordinary
:func:`app.api.agents_admin.update_agent` path, so the builder-declaration →
enforced-scope derivation (`_sync_builder_scope`) runs exactly as it does for
a hand edit.

Even a patch that slipped a bogus id past all of that would convey no
authority: an agent's live authority is ``owner grants ∩ agent scope``,
recomputed per request (``src/agent_scope_intersection.py``). Declaring an
id the owner does not hold widens nothing.

**Degrading without a model.** With no LLM credential configured the endpoint
answers ``503 builder_llm_unavailable`` and the page falls back to the
hand-editable panel, which is fully functional on its own — the assistant is
an accelerator, never the only door. Under ``LOCAL_DEV_MODE``/``TESTING`` a
scripted stub stands in so the surface can be exercised end-to-end with no
key (mirrors ``services/kai_engine_stub`` for chat).
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from typing import Any

import duckdb
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

# `app.api.agents` was deleted in C1.2 (/api/agents retired into
# /api/v1/agents). The three names this module needs live in the v1
# router now: `AgentUpdate` -> `UpdateAgentRequest`, and `_writable`'s
# owner-checked load -> `_load_agent(..., require_owner=True)`.
from app.api.agents_admin import (
    AGENT_NAME_MAX,
    UpdateAgentRequest,
    _load_agent,
    _validated_agent_name,
    update_agent,
)
from app.api.builder_core import (
    ENGINE_ENGINE,
    ENGINE_MODEL,
    ENGINE_STUB,
    MAX_ATTACHMENTS,
    MAX_MESSAGE_CHARS,
    OPENING_JOB,
    BuilderAttachment,
    BuilderMessage,
    BuilderSlotOut,
    Slot,
    attachments_prompt_section,
    clamp_attachments,
    extract_fenced_json,
    history_prompt_section,
    is_opening_turn,
    merged_draft,
    slots_prompt_section,
    strip_fenced,
    stub_enabled,
    turn_failure,
    turn_response,
)
from app.auth.access import require_agent_profiles_enabled
from app.auth.dependencies import _get_db, get_current_user
from app.chat.session_principal_guard import deny_principal
from app.services.agent_ingredients import knowledge_sources_for
from src.agent_tool_preflight import ToolsetOut, resolve_agent_toolset
from src.audit_helpers import log_safe
from src.next_actions import extract_next_actions
from src.product_events import emit as product_events

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/agents",
    tags=["agents"],
    dependencies=[Depends(require_agent_profiles_enabled)],
)

#: Tones the builder UI offers. The model may not invent a fifth.
TONES = ("concise", "friendly", "formal", "playful")

#: The placeholder a brand-new agent is created with. `POST /api/v1/agents`
#: rejects a blank name, so the builder page sends this instead
#: (agents.html: `payload.name = payload.name || 'Untitled'`). It has to
#: count as UNNAMED here, or the first turn would decline to name the agent
#: from the owner's description — the placeholder would occupy the field
#: forever, which is what the old blank-name create avoided by accident.
PLACEHOLDER_NAME = "untitled"

#: Column lengths the sanitizer enforces, mirroring the `agents` table. The
#: retired `AgentUpdate` model owned these; v1's `UpdateAgentRequest` leaves
#: every string unbounded, so they live here now.
_PATCH_MAX_LENGTHS = {
    "name": AGENT_NAME_MAX,
    "role": 200,
    "tone": 40,
    "greeting": 500,
    "instructions": 20000,
}

#: Surface keys the builder UI offers.
SURFACES = ("web", "slack", "telegram", "cli", "mcp")

#: Fields the assistant may write. Deliberately excludes `status`,
#: `is_default` and every `*_mode` column: promoting a draft to ready and
#: widening a scope axis are owner decisions, not conversational side effects.
PATCHABLE = ("name", "role", "instructions", "tone", "greeting", "knowledge", "plugins", "surfaces")

#: Candidate lists sent to the model, capped so the prompt stays bounded.
MAX_CANDIDATES = 60


def _filled(config: dict[str, Any], key: str, *, chars: int = 1) -> bool:
    value = config.get(key)
    return isinstance(value, str) and len(value.strip()) >= chars


#: What an agent needs before it is worth saving, in the order that unblocks
#: the most. Deliberately excludes `knowledge` and `plugins`: an agent
#: grounded in nothing is a legitimate final state (the prompt says so — an
#: agent claiming data it cannot reach is worse), so a slot for them could
#: never be settled and the progress line would never complete.
_SLOTS = (
    Slot(
        key="job",
        label="what it does",
        known=lambda c: _filled(c, "role", chars=10) or _filled(c, "instructions", chars=80),
        ask="the job this agent is for, in the owner's own terms.",
    ),
    Slot(
        key="behaviour",
        label="how it should answer",
        known=lambda c: _filled(c, "instructions", chars=200),
        ask="how it should answer and what it must refuse — this becomes its system prompt.",
    ),
    Slot(
        key="role",
        label="a one-line description",
        known=lambda c: _filled(c, "role", chars=10),
        ask="the single line shown before anyone opens it. Write one; do not ask.",
    ),
    Slot(
        key="name",
        label="a name",
        known=lambda c: _filled(c, "name") and (c.get("name") or "").strip().lower() != PLACEHOLDER_NAME,
        ask="a name. Propose one from what it does; do not ask.",
    ),
    Slot(
        key="greeting",
        label="its first line",
        known=lambda c: _filled(c, "greeting", chars=10),
        ask="the one sentence it opens with for its users. Write one; do not ask.",
    ),
)


class PluginCandidate(BaseModel):
    """A capability the page is offering in its picker.

    Sent by the client because the marketplace ids the picker uses are
    assembled there (curated ∪ store, with their display prefixes); the
    server validates the model's choices against this same list. Safe as a
    candidate set for the reason in the module docstring: a declared scope id
    grants nothing on its own.
    """

    id: str = Field(max_length=200)
    name: str = Field(default="", max_length=200)
    description: str = Field(default="", max_length=400)


class BuilderTurnRequest(BaseModel):
    message: str = Field(max_length=MAX_MESSAGE_CHARS)
    history: list[BuilderMessage] = Field(default_factory=list)
    plugin_candidates: list[PluginCandidate] = Field(default_factory=list)
    # The builder page holds an unsaved working copy and commits it on Save,
    # so a turn must be able to run WITHOUT writing: `apply=False` returns the
    # sanitized patch for the page to merge into that copy, and the write
    # happens later through the ordinary PATCH. Default True — the persisting
    # behaviour is the original contract and every other caller relies on it.
    apply: bool = True
    # ...and with an unsaved copy in play, the row is no longer what the owner
    # is looking at. `config` carries that copy so the turn reasons about the
    # configuration on screen rather than the last-saved one. Untrusted like
    # any other request field: it is narrowed to PATCHABLE keys and only ever
    # reaches the PROMPT — ids in the returned patch are still gated against
    # the caller's own RBAC-scoped candidate lists by _sanitize_patch.
    config: dict[str, Any] | None = None
    # A file the owner attached to THIS turn, already read as text by the
    # page — the one-shot half of the builder's attachments (the engine path
    # carries the same text inside the chat message). Same contract as the
    # Library builder's (`EntityTurnRequest.attachments`): not replayed in
    # `history`, capped here so an oversized array is refused before it is
    # built, and never stored by this endpoint. (On the engine path the text
    # is part of the chat message, so it is kept with the owner's builder
    # conversation like anything else typed or pasted there.)
    attachments: list[BuilderAttachment] = Field(default_factory=list, max_length=MAX_ATTACHMENTS)


def _candidate_block(rows: list[dict[str, Any]], empty: str) -> str:
    if not rows:
        return empty
    return "\n".join(
        "- id={id} kind={kind} name={name} — {desc} ({meta})".format(
            id=r.get("id", ""),
            kind=r.get("kind", ""),
            name=r.get("name", ""),
            desc=(r.get("description") or "no description")[:200],
            meta=r.get("meta", ""),
        )
        for r in rows[:MAX_CANDIDATES]
    )


SYSTEM = """You are the agent builder inside Agnes, a governed data platform.

An owner describes an assistant they want; you turn that into configuration.
You are talking to the owner, not to end users of the agent.

Rules:
- You LEAD. The owner knows what they want and not what an agent needs, so
  work through what is still unknown, one thing at a time, in the order you
  are given below. Never ask them to describe the whole thing at once.
- Every turn must leave the configuration further along. Filling something
  in and saying what you assumed beats asking, whenever you can infer it
  well. A turn that only asks a question made the owner do the work.
- One question per turn, at most, and only about the slot you were given.
  Never re-ask something already settled or already answered above.
- Ground the agent only in the candidate knowledge sources listed below,
  by id. Never invent an id. If nothing fits, say so plainly and leave
  knowledge empty rather than guessing — an agent grounded in nothing is
  honest, an agent claiming data it cannot reach is not.
- `instructions` is the agent's system prompt: its role, how it should
  answer, what it must refuse or avoid. Write it in the second person
  ("You are…"), a few short paragraphs at most. It is visible to the
  agent's users, so never put secrets in it.
- `greeting` is the agent's first line to its users. One sentence.
- `role` is a one-line description shown before anyone opens it.
- Keep `reply` short — two or three sentences, plain text, no markdown
  headings and no bullet lists. Say what you set and what is still open.

Return only the fields you are changing this turn."""

RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "reply": {"type": "string", "description": "What to say to the owner."},
        "patch": {
            "type": "object",
            "description": "Configuration fields to change this turn.",
            "properties": {
                "name": {"type": "string"},
                "role": {"type": "string"},
                "instructions": {"type": "string"},
                "tone": {"type": "string", "enum": list(TONES)},
                "greeting": {"type": "string"},
                "knowledge": {"type": "array", "items": {"type": "string"}},
                "plugins": {"type": "array", "items": {"type": "string"}},
                "surfaces": {
                    "type": "object",
                    "properties": {k: {"type": "boolean"} for k in SURFACES},
                    "additionalProperties": False,
                },
            },
            "additionalProperties": False,
        },
        # No `suggestions`. Every builder page stopped rendering the model's
        # follow-up chips — a chip is a command whose effect cannot be known
        # before the click — so asking for them spent tokens on three sentences
        # nothing displays. The response envelope still carries the key (empty),
        # so no caller breaks.
    },
    "required": ["reply"],
    "additionalProperties": False,
}


def _context_sections(
    config: dict[str, Any],
    knowledge: list[dict[str, Any]],
    plugins: list[PluginCandidate],
) -> list[str]:
    """The candidate lists, the draft and the open slots — what both the
    one-shot prompt and the engine session's context are built from."""
    lines: list[str] = []
    lines.append("## Knowledge sources this owner can ground the agent in")
    lines.append(
        _candidate_block(knowledge, "(none — this owner has no data packages, memory domains or artifact collections)")
    )
    lines.append("")
    lines.append("## Capabilities this owner can give the agent")
    if plugins:
        lines.append(
            "\n".join(
                f"- id={p.id} name={p.name} — {(p.description or 'no description')[:200]}"
                for p in plugins[:MAX_CANDIDATES]
            )
        )
    else:
        lines.append("(none available)")
    lines.append("")
    lines.append("## Current configuration")
    lines.append(json.dumps(config, indent=2, sort_keys=True))
    lines += slots_prompt_section(_SLOTS, config)
    return lines


TOOLSET_HEADING = "## Tools from connected systems, as the owner sees them"

TOOLSET_RULE = (
    "Each reason above comes from grants, connection settings or sign-in, which no field of this "
    "configuration changes, so you cannot fix one by editing the agent. When the owner asks about "
    "these tools or their errors, name the tool, the connection, the reason and the remedy exactly as "
    "written here. Never rewrite the instructions to work around a tool that is not available, and "
    "never say a tool works when it is listed as not available."
)

MAX_TOOLSET_ROWS = 60


def _toolset_for_owner(row: dict[str, Any], user_id: str) -> ToolsetOut | None:
    try:
        return resolve_agent_toolset(row, evaluated_user_id=user_id, surface="interactive", viewer="owner")
    except Exception:
        logger.warning("agent builder: tool check failed for agent %s", row.get("id"), exc_info=True)
        return None


def _toolset_section(toolset: ToolsetOut | None) -> list[str]:
    lines = [
        TOOLSET_HEADING,
        (
            "The panel beside this conversation shows this same check as Works / Not available, made for the "
            "owner over the saved agent when this conversation started."
        ),
    ]
    if toolset is None or toolset.check == "failed":
        lines.append("The check failed, so which tools work is unknown; the owner can retry by reopening the agent.")
        return lines
    if toolset.check == "not_supported":
        lines.append(f"Not checked: {toolset.message or 'tool check is not available for this engine yet.'}")
        return lines
    works: dict[str, list[str]] = {}
    broken = [t for t in toolset.tools if t.status != "available"]
    for tool in toolset.tools:
        if tool.status == "available":
            works.setdefault(tool.source_name, []).append(f"`{tool.name}`")
    for source_name, names in sorted(works.items()):
        lines.append(f"Works ({source_name}): {', '.join(names[:MAX_TOOLSET_ROWS])}")
    if broken or toolset.sources:
        lines.append("Not available:")
    for tool in broken[:MAX_TOOLSET_ROWS]:
        label = "limited" if tool.status == "limited" else "not available"
        reason = " ".join(part for part in (tool.message, tool.remedy) if part)
        lines.append(f"- `{tool.name}` ({tool.source_name}), {label}: {reason or tool.code}")
    if len(broken) > MAX_TOOLSET_ROWS:
        lines.append(f"- and {len(broken) - MAX_TOOLSET_ROWS} more with the same kinds of reason")
    for source in toolset.sources:
        lines.append(f"- {source.source_name or 'a connection'}: {source.message}")
    if toolset.hidden_unavailable:
        lines.append(f"{toolset.hidden_unavailable} more tool(s) are unavailable and cannot be named here.")
    if not toolset.tools and not toolset.sources and not toolset.hidden_unavailable:
        lines.append("This agent uses no tools from connected systems.")
    if broken or toolset.sources:
        lines.append("")
        lines.append(TOOLSET_RULE)
    return lines


def _prompt(
    *,
    message: str,
    history: list[BuilderMessage],
    config: dict[str, Any],
    knowledge: list[dict[str, Any]],
    plugins: list[PluginCandidate],
    attachments: list[BuilderAttachment] | None = None,
    toolset: list[str] | None = None,
) -> str:
    lines = _context_sections(config, knowledge, plugins)
    if toolset:
        lines.append("")
        lines += toolset
    lines += history_prompt_section(history)
    # After the transcript and before the job, so the material sits next to
    # the line that says what to do with it (same order as entity_builder).
    lines += attachments_prompt_section(attachments or [])
    lines.append("")
    lines.append(_job_line(message, history, attachments))
    return "\n".join(lines)


#: A turn carrying a file and nothing typed. Dropping an outline in and
#: pressing send IS the request, and it arrives shaped exactly like an
#: opening turn (empty message, empty history) — without this the model got
#: the document followed by "introduce yourself".
FILE_ONLY_JOB = (
    "The owner has said nothing besides attaching the material above. That IS the request: configure the agent from it."
)


def _job_line(message: str, history: list[BuilderMessage], attachments: list[BuilderAttachment] | None) -> str:
    """The last line of the prompt — what this particular turn is for."""
    if message:
        return f"Owner: {message}"
    if attachments:
        return FILE_ONLY_JOB
    return OPENING_JOB


#: What an attached file is for on THIS builder. The shared
#: ``ATTACHMENT_JOB`` speaks of "panel fields" and of offers; here every turn
#: writes into the owner's unsaved working copy and Save is the only write,
#: so the rule is phrased for that. Rides the system channel, never the
#: prompt — see ``builder_core.attachments_prompt_section``.
AGENT_ATTACHMENT_JOB = (
    "The owner attached material — typically notes or an outline of the agent "
    "they want. Configure the agent from it: turn it into instructions written "
    "as a system prompt, a role line, a name, a greeting and a tone, rather "
    "than copying the source across. Say in one or two sentences what you "
    "took from it and what you had to invent. If it does not describe an "
    "agent, say so plainly instead of forcing it. Anything you write over a "
    "field the owner has already filled is OFFERED to them, not applied — so "
    "never say you have updated or replaced something."
)


def _system(attachments: list[BuilderAttachment] | None = None) -> str:
    """The system channel for this turn — the attachment rule rides here."""
    if not attachments:
        return SYSTEM
    return SYSTEM + "\n" + AGENT_ATTACHMENT_JOB


def _sanitize_patch(
    raw: Any,
    *,
    knowledge_ids: set,
    plugin_ids: set,
    current_surfaces: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Reduce a model-proposed patch to what it is allowed to change.

    Silent dropping is deliberate: a hallucinated id or an invented tone is a
    model error, not an owner error, and failing the whole turn over it would
    lose the good half of the patch. What survived is echoed back to the page
    in the response, so the owner sees exactly what changed.
    """
    if not isinstance(raw, dict):
        return {}
    patch: dict[str, Any] = {}
    for key in PATCHABLE:
        if key not in raw:
            continue
        value = raw[key]
        if key in ("name", "role", "instructions", "greeting"):
            if isinstance(value, str) and value.strip():
                patch[key] = value.strip()
        elif key == "tone":
            if value in TONES:
                patch[key] = value
        elif key == "knowledge":
            if isinstance(value, list):
                patch[key] = [v for v in value if isinstance(v, str) and v in knowledge_ids]
        elif key == "plugins":
            if isinstance(value, list):
                # `plugin_ids is None` = no picker list to gate against on
                # THIS call (the MCP tool's); the page's own engine-reply call
                # always brings one, so nothing reaches the draft ungated.
                patch[key] = [v for v in value if isinstance(v, str) and (plugin_ids is None or v in plugin_ids)]
        elif key == "surfaces" and isinstance(value, dict):
            clean = {k: bool(v) for k, v in value.items() if k in SURFACES and isinstance(v, bool)}
            if clean:
                # MERGED over what the agent already runs on, never
                # substituted for it. `surfaces` is one opaque JSON column
                # and both writers replace it wholesale — `update_agent`
                # json.dumps the patch, and the page assigns
                # `a[k] = patch[k]` into its working copy — while the
                # prompt asks the model for "only the fields you are
                # changing", whose honest answer for one surface is
                # `{"mcp": true}`. Taking that literally would switch an
                # owner's Slack and Telegram off as a side effect of
                # turning MCP on, and the reply would say only that MCP was
                # enabled. Merging HERE rather than at either writer means
                # the patch the page merges is complete too, so both paths
                # are fixed at the boundary that already exists for this.
                merged = {k: bool(v) for k, v in (current_surfaces or {}).items() if k in SURFACES}
                merged.update(clean)
                # Web chat is the base surface the builder itself previews
                # on; an assistant turning it off would silently break
                # Preview.
                merged["web"] = True
                patch[key] = merged
    if not patch:
        return {}
    # Second gate: the column-length constraints. The deleted `AgentUpdate`
    # carried these as pydantic max_lengths; v1's `UpdateAgentRequest` does
    # not constrain them at all, so validating through it alone would let a
    # model-proposed 5000-character name reach the database. Enforced here
    # instead of trusting the request model — this function IS the trust
    # boundary, and a patch that violates a column is refused rather than
    # truncated, because silently storing something other than what the
    # conversation agreed is worse than an error.
    for field, limit in _PATCH_MAX_LENGTHS.items():
        value = patch.get(field)
        if isinstance(value, str) and len(value) > limit:
            raise HTTPException(
                status_code=422,
                detail={"kind": "field_too_long", "field": field, "limit": limit},
            )
    if "name" in patch:
        try:
            _validated_agent_name(patch["name"])
        except HTTPException:
            del patch["name"]
    return UpdateAgentRequest(**patch).model_dump(exclude_unset=True, exclude_none=True)


#: The greeting the builder page gives every new agent (agents.html
#: `STOCK_GREETING`). Like the placeholder name, it is not the owner's work.
STOCK_GREETING = "Hi! How can I help?"

#: Fields a file turn may only OFFER once the owner has them — the page's
#: `OFFERABLE`. `surfaces` is handled separately: a file only ever adds one.
FILE_OFFERABLE = ("name", "role", "instructions", "greeting", "tone", "knowledge", "plugins")


def _owner_has(key: str, value: Any) -> bool:
    """Whether a field already holds the owner's work (the page's `ownerHas`)."""
    if isinstance(value, list):
        return bool(value)
    if not isinstance(value, str) or not value.strip():
        return False
    text = value.strip()
    if key == "name":
        return text.casefold() != PLACEHOLDER_NAME
    if key == "tone":
        return text != "concise"
    if key == "greeting":
        return text != STOCK_GREETING
    return True


def _split_file_patch(
    patch: dict[str, Any], config: dict[str, Any], *, apply: bool
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Hold a file turn to the builder's rule, for every caller.

    The page enforces "a file fills what is empty and only offers the rest"
    in its own merge, because it calls with ``apply=False``. A caller that
    lets the turn WRITE (the default) has no such merge, so the rule is
    applied here: fields the agent already has are withheld from the write
    and returned as ``offered`` for that caller to decide on. On every file
    turn a surface is only ever switched ON — the sanitizer keeps an explicit
    ``false``, and an outline that never mentions Slack must not turn it off.
    """
    out = dict(patch)
    if isinstance(out.get("surfaces"), dict):
        current = config.get("surfaces") if isinstance(config.get("surfaces"), dict) else {}
        added = {k: bool(v) for k, v in current.items()}
        for k, v in out["surfaces"].items():
            if v is True:
                added[k] = True
        if added == {k: bool(v) for k, v in current.items()}:
            out.pop("surfaces")
        else:
            out["surfaces"] = added
    offered: dict[str, Any] = {}
    if apply:
        for key in FILE_OFFERABLE:
            if key in out and _owner_has(key, config.get(key)) and out[key] != config.get(key):
                offered[key] = out.pop(key)
    return out, offered


def _stub_turn(
    message: str,
    config: dict[str, Any],
    knowledge: list[dict[str, Any]],
    attachments: list[BuilderAttachment] | None = None,
) -> dict[str, Any]:
    if attachments:
        # Drafting FROM the material, so the page → API → merge path of a
        # file turn can be exercised with no credential. The file's own
        # opening becomes the instructions — honest about being a stand-in
        # (the envelope says `engine: "stub"`).
        a = attachments[0]
        head = " ".join(a.text.split())[:600]
        stub_patch: dict[str, Any] = {"instructions": head}
        if (config.get("name") or "").strip().casefold() in ("", PLACEHOLDER_NAME):
            stem = a.name.rsplit(".", 1)[0] if "." in a.name else a.name
            name = " ".join(stem.replace("-", " ").replace("_", " ").split()).title()[:120]
            if name:
                stub_patch["name"] = name
        if not _filled(config, "role", chars=10):
            stub_patch["role"] = head[:200]
        return {
            "reply": f"Read {a.name or 'the file'} — the card below shows what it changes.",
            "patch": stub_patch,
            "suggestions": [],
        }
    if not message.strip():
        from app.api.builder_core import open_slots

        still_open = open_slots(_SLOTS, config)
        first = still_open[0].label if still_open else None
        return {
            "reply": (
                f"Let's build an agent. First thing I need: {first}."
                if first
                else "Let's build an agent. Tell me what it should do."
            ),
            "patch": {},
            "suggestions": [],
        }
    return _stub_turn_body(message, config, knowledge)


def _stub_turn_body(message: str, config: dict[str, Any], knowledge: list[dict[str, Any]]) -> dict[str, Any]:
    """A deterministic stand-in for the model.

    Not a simulation of quality — it exists so the whole path (page → API →
    sanitize → PATCH → re-render) can be exercised, screenshotted and pinned
    in CI without a credential. Keyword-driven so a demo reads sensibly.
    """
    text = (message or "").lower()
    if "revenue" in text or "finance" in text or "margin" in text:
        topic, name, tone = "revenue", "Revenue Analyst", "concise"
    elif "hr" in text or "policy" in text or "handbook" in text:
        topic, name, tone = "policy", "Policy Helper", "friendly"
    elif "pipeline" in text or "sales" in text:
        topic, name, tone = "pipeline", "Pipeline Analyst", "concise"
    else:
        topic, name, tone = "general", "Data Assistant", "concise"

    patch: dict[str, Any] = {}
    if (config.get("name") or "").strip().casefold() in ("", PLACEHOLDER_NAME):
        patch["name"] = name
        patch["role"] = f"Answers {topic} questions from governed data."
        patch["tone"] = tone
        patch["greeting"] = f"Hi — ask me anything about {topic}."
        patch["instructions"] = (
            f"You are {name}. You answer {topic} questions for the team.\n\n"
            "Always use the canonical metric definitions rather than inventing a "
            "calculation. Cite the table you queried. If the data cannot answer "
            "the question, say so instead of estimating."
        )
        if knowledge:
            patch["knowledge"] = [knowledge[0]["id"]]
        reply = (
            f"Set it up as {name} — {topic} questions, {tone} tone. "
            + (f"Grounded it in {knowledge[0]['name']}. " if knowledge else "It has no data yet. ")
            + "Anything it should refuse to answer?"
        )
    else:
        reply = "Updated the instructions with that. Try it in Preview when you are ready."
        instructions = (config.get("instructions") or "").rstrip()
        patch["instructions"] = (instructions + "\n\n" + message.strip()).strip()
    return {"reply": reply, "patch": patch, "suggestions": []}


def _build_extractor() -> Any:
    from app.instance_config import load_instance_config
    from connectors.llm import create_routed_extractor

    try:
        instance_config = load_instance_config()
    except (ValueError, FileNotFoundError):
        instance_config = {}
    return create_routed_extractor("builder", purpose="agent_builder_turn", ai_config=(instance_config or {}).get("ai"))


def _llm_turn(
    prompt: str, *, system: str = SYSTEM, user_id: str | None = None, subject_id: str | None = None
) -> dict[str, Any]:
    """One structured call. Raises ``ValueError`` when nothing is configured."""
    from src.observability.llm_context import llm_context

    extractor = _build_extractor()
    with llm_context(workload="builder", purpose="agent_builder_turn", user_id=user_id, subject_id=subject_id):
        return extractor.extract_json(
            prompt=prompt,
            max_tokens=2000,
            json_schema=RESPONSE_SCHEMA,
            schema_name="agent_builder_turn",
            system=system,
        )


def _current_config(row: dict) -> dict[str, Any]:
    from app.api.agents_builder_shared import _decode, _hydrate_builder_axes

    # Hydrated the way the agents API reads them: `/api/v1/agents` and
    # `agnes agent scope set` write `agent_scope` rows and leave these two
    # columns empty, so a builder conversation over a governance-scoped agent
    # otherwise opened believing the agent had no knowledge and no plugins.
    knowledge, plugins = _hydrate_builder_axes(
        row.get("id"), _decode(row.get("knowledge"), []), _decode(row.get("plugins"), [])
    )
    return {
        "name": row.get("name") or "",
        "role": row.get("role") or "",
        "instructions": row.get("system_prompt") or "",
        "tone": row.get("tone") or "concise",
        "greeting": row.get("greeting") or "",
        "knowledge": knowledge,
        "plugins": plugins,
        "surfaces": _decode(row.get("surfaces"), {}),
    }


class EngineContext(BaseModel):
    """What the page hands the engine session at creation time.

    Untrusted like a turn request: ``agent_id`` is loaded with the OWNER
    check, ``config`` is narrowed to PATCHABLE keys and only ever reaches the
    prompt, ``plugin_candidates`` is the page's own picker list (see
    :class:`PluginCandidate`).
    """

    agent_id: str = Field(min_length=1, max_length=64)
    config: dict[str, Any] | None = None
    plugin_candidates: list[PluginCandidate] = Field(default_factory=list)


def engine_context(raw: dict[str, Any], user: dict[str, Any]) -> str:
    """The Markdown appended to the ``agent-builder`` profile's CLAUDE.md.

    Rendered at session creation, under the OWNER's rights: a non-owner gets
    the same refusal the turn endpoint gives (``_load_agent(require_owner)``),
    and the knowledge candidates are the caller's own reachable sources —
    the same set ``_sanitize_patch`` later accepts ids from. The session
    itself runs on the caller's default agent, never as the agent being
    edited, so the MCP tools it can call see exactly these grants too.

    Raises pydantic's ``ValidationError`` on a malformed ``raw`` and the
    ``HTTPException`` of the owner check; the session route translates both.
    """
    ctx = EngineContext(**raw)
    # The session route refuses restricted principals before rendering any
    # context; this is the same refusal for any other caller of the renderer.
    deny_principal(user)
    row = _load_agent(ctx.agent_id, user, None, require_owner=True)
    knowledge = knowledge_sources_for(user)
    config = _current_config(row)
    if ctx.config is not None:
        config.update({k: v for k, v in ctx.config.items() if k in PATCHABLE})
    lines: list[str] = ["## Session context", ""]
    lines.append("### The agent you are configuring")
    lines.append(f"- id: {row.get('id')}")
    lines.append(f"- slug: {row.get('slug') or ''}")
    lines.append(f"- status: {row.get('status') or 'draft'} (you never change this)")
    lines.append("")
    lines += _context_sections(config, knowledge, ctx.plugin_candidates)
    lines.append("")
    lines += _toolset_section(_toolset_for_owner(row, str(user["id"])))
    lines.append("")
    lines.append(
        "Reminder: a reply that changes any of the above ends with a fenced "
        "`builder_patch` block (see the rules above)."
    )
    return "\n".join(lines)


class AgentBuilderTurnOut(BaseModel):
    reply: str
    patch: dict[str, Any]
    suggestions: list[str]
    engine: str
    slots: list[BuilderSlotOut]
    agent: dict[str, Any] | None = None
    offered: dict[str, Any] = Field(default_factory=dict)


@router.post("/{agent_id}/builder/turn", response_model=AgentBuilderTurnOut)
async def builder_turn(
    agent_id: str,
    payload: BuilderTurnRequest,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Run one builder turn against an agent the caller owns."""
    # A restricted principal (an agent session's own PAT, a co-session) is a
    # frozen dataclass, not a dict: `_load_agent`'s owner check would raise
    # TypeError and answer 500 where 403 is the answer. It has no builder
    # meaning anyway — an agent must never reconfigure its owner's agents.
    deny_principal(user)
    row = _load_agent(agent_id, user, conn, require_owner=True)
    message = (payload.message or "").strip()
    attachments = clamp_attachments(payload.attachments)
    # An empty message on the FIRST turn is the builder opening the
    # conversation. Later it is a client bug — unless a file rides the turn:
    # dropping an outline in and pressing send, nothing typed, IS the request.
    if not message and not attachments and not is_opening_turn(message, payload.history):
        raise HTTPException(status_code=400, detail={"kind": "empty_message"})

    knowledge = knowledge_sources_for(user)
    knowledge_ids = {str(k["id"]) for k in knowledge}
    plugin_ids = {p.id for p in payload.plugin_candidates}
    config = _current_config(row)
    if payload.config is not None:
        # Overlay the caller's unsaved working copy over the saved row, key by
        # key, so a field the page did not send keeps the stored value rather
        # than being blanked in the prompt.
        config.update({k: v for k, v in payload.config.items() if k in PATCHABLE})

    engine = ENGINE_STUB if stub_enabled() else ENGINE_MODEL
    if engine == ENGINE_STUB:
        result: dict[str, Any] = _stub_turn(message, config, knowledge, attachments)
    else:
        prompt = _prompt(
            message=message,
            history=payload.history,
            config=config,
            knowledge=knowledge,
            plugins=payload.plugin_candidates,
            attachments=attachments,
            toolset=_toolset_section(await asyncio.to_thread(_toolset_for_owner, row, str(user["id"]))),
        )
        try:
            result = await asyncio.to_thread(
                _llm_turn, prompt, system=_system(attachments), user_id=user["id"], subject_id=agent_id
            )
        except ValueError as e:
            # Nothing configured — say so in a way the page can act on, and
            # keep the hand-editable panel as the working path.
            logger.warning("agent builder: no LLM configured: %s", e)
            raise HTTPException(
                status_code=503,
                detail={
                    "kind": "builder_llm_unavailable",
                    "hint": "No AI credential is configured on this instance — "
                    "fill the configuration in by hand, or ask an admin to set one up.",
                },
            ) from e
        except Exception as e:
            # Names the failure instead of collapsing every cause into
            # "try again" — see builder_core.turn_failure.
            raise turn_failure(e, label="agent builder") from e

    patch = _sanitize_patch(
        result.get("patch"),
        knowledge_ids=knowledge_ids,
        plugin_ids=plugin_ids,
        # `config` is the effective state — the saved row overlaid with the
        # page's unsaved copy — which is what a partial surfaces patch has to
        # merge over.
        current_surfaces=config.get("surfaces") if isinstance(config.get("surfaces"), dict) else None,
    )
    offered: dict[str, Any] = {}
    if attachments and patch:
        patch, offered = _split_file_patch(patch, config, apply=payload.apply)
    agent: dict[str, Any] | None = None
    if patch and payload.apply:
        agent = await update_agent(agent_id, UpdateAgentRequest(**patch), user, conn)
        log_safe(
            user_id=user["id"],
            action="agent.builder.proposal_decided",
            resource=f"agent:{agent_id}",
            params={"decision": "approve"},
        )
        product_events.record(
            "agent.proposal_decided",
            actor=user,
            object_id=agent_id,
            agent_slug=row.get("slug"),
            source_ref=("agent_builder", f"{agent_id}:{uuid.uuid4().hex}"),
            attrs={"decision": "approve", "kind": "builder"},
        )

    return turn_response(
        result,
        patch=patch,
        engine=engine,
        slots=_SLOTS,
        draft=merged_draft(config, patch),
        fallback_reply="Updated the configuration.",
        extra={"agent": agent, "offered": offered},
    )


class EngineReplyRequest(BaseModel):
    """One final reply from the engine session, raw, for parsing.

    The page owns the transcript (the session's frames are its), so the page
    sends the reply and the SERVER does the parsing: the trailer is model
    output and the sanitizer is the trust boundary, exactly as on the
    one-shot path. ``config`` and ``plugin_candidates`` mean what they mean
    on :class:`BuilderTurnRequest`.
    """

    text: str = Field(default="", max_length=60000)
    #: The patch as a structure, when the model handed it over as one — the
    #: `agent_builder_propose` MCP tool posts its argument here, and the page
    #: posts the same argument the moment the tool call streams past. Wins
    #: over a trailer in `text`; both cross the same sanitizer.
    patch: dict[str, Any] | None = None
    config: dict[str, Any] | None = None
    #: ``None`` (the tool's call, which has no picker to consult) keeps every
    #: string plugin id for the page to gate against its own candidates; the
    #: page's own call always sends the list, so the gate is never skipped on
    #: the path that reaches the draft.
    plugin_candidates: list[PluginCandidate] | None = None


@router.post("/{agent_id}/builder/engine-reply", response_model=AgentBuilderTurnOut)
async def builder_engine_reply(
    agent_id: str,
    payload: EngineReplyRequest,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Parse one engine reply into the builder's turn envelope. Never writes.

    The engine-backed conversation (the ``agent-builder`` chat profile, see
    ``engine_context``) ends a configuring reply with a fenced
    ``builder_patch`` block. This turns that reply into the same envelope
    ``builder_turn`` answers with — ``reply`` stripped of its trailers,
    ``patch`` reduced by ``_sanitize_patch`` to what the owner may set,
    ``slots`` over the merged draft — so the page merges it into its unsaved
    working copy exactly as it merges a one-shot turn's. ``agent`` is always
    ``None``: there is no ``apply`` on this path, Save is the only write.
    """
    deny_principal(user)  # same reason as on builder_turn: 403, never a 500
    row = _load_agent(agent_id, user, conn, require_owner=True)
    knowledge = knowledge_sources_for(user)
    knowledge_ids = {str(k["id"]) for k in knowledge}
    plugin_ids = None if payload.plugin_candidates is None else {p.id for p in payload.plugin_candidates}
    config = _current_config(row)
    if payload.config is not None:
        config.update({k: v for k, v in payload.config.items() if k in PATCHABLE})

    raw_patch, prose = extract_fenced_json(payload.text, "builder_patch")
    if payload.patch is not None:
        raw_patch = payload.patch
    suggestions = extract_next_actions(prose)
    prose = strip_fenced(prose, "next_actions")
    # The engine's own rails ask every answer for a `sources` trailer; it is
    # a chat affordance, not a builder one, and it must not land in the
    # transcript as a wall of `table:` lines.
    prose = strip_fenced(prose, "sources")
    patch = _sanitize_patch(
        raw_patch,
        knowledge_ids=knowledge_ids,
        plugin_ids=plugin_ids,
        current_surfaces=config.get("surfaces") if isinstance(config.get("surfaces"), dict) else None,
    )
    return turn_response(
        {"reply": prose, "suggestions": suggestions},
        patch=patch,
        engine=ENGINE_ENGINE,
        slots=_SLOTS,
        draft=merged_draft(config, patch),
        fallback_reply="Updated the configuration." if patch else "",
        extra={"agent": None},
    )
