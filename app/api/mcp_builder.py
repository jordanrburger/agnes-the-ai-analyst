"""One turn of the MCP-source builder's conversation.

The fourth turn endpoint, and the one where the interview earns the most.
Registering an MCP source is not a form, it is a lifecycle: eleven fields on
``CreateMCPSourceRequest``, then introspect → classify → test → materialize,
plus OAuth client registration, a secret, and per-tool grants. An admin is
expected to know that order and nothing tells them.

What makes this different from its three siblings, and better suited to being
led: **the model is not inventing content, it is running a known procedure and
reporting.** The exact values still arrive by paste — a URL, a secret's env var
name — because those are values from another system and prose would add a
transcription step and a chance to invent a plausible wrong string (the
criterion in the conversational-entity-builder spec). The conversation
sequences the work and names the next unknown; the panel takes the values.

Same trust boundary as everywhere else: ``_sanitize_patch`` is where model
output stops being untrusted. Two rules it enforces that the others do not
need:

* **A URL is never invented.** The model may only propose a url the admin has
  already typed into the panel — it can reformat or correct nothing. An
  endpoint the admin did not choose is a request to an arbitrary host made in
  the instance's name.
* **A secret is never a value.** ``auth_secret_env`` names an environment
  variable; a model proposing anything that looks like a token instead of a
  variable name has it dropped.

It proposes and never writes, like the package builder and for a related
reason: registering a source and granting its tools widens what agents can
reach.
"""

from __future__ import annotations

from app.instance_config import with_brand
import asyncio
import logging
import re
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.builder_core import (
    ENGINE_MODEL,
    ENGINE_STUB,
    MAX_MESSAGE_CHARS,
    OPENING_JOB,
    BuilderMessage,
    BuilderSlotOut,
    Slot,
    history_prompt_section,
    is_opening_turn,
    merged_draft,
    open_slots,
    panel_prompt_section,
    slots_prompt_section,
    stub_enabled,
    turn_failure,
    turn_response,
)
from app.auth.access import require_admin
from src.mcp_catalog import (
    endpoint_matches,
    fill_endpoint,
    find_catalog_entry_by_text,
    match_catalog_entry,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/admin/mcp-sources",
    tags=["admin"],
    dependencies=[Depends(require_admin)],
)

#: Fields a turn may propose. Deliberately excludes `enabled` (an operator
#: decision), `auth_secret_env`'s VALUE, and anything about grants — a
#: conversation adjacent to widening tool reach proposes, and the admin presses
#: the button having seen what it would write.
PATCHABLE = ("name", "transport", "url", "command", "args", "auth_method", "auth_secret_env", "scope")

TRANSPORTS = ("stdio", "http", "sse")
AUTH_METHODS = ("", "bearer", "oauth")
SCOPES = ("shared", "per_user")

MAX_NAME_CHARS = 120

#: An env var name, which is what `auth_secret_env` holds. A model that
#: proposes a token here instead has it dropped — see the module docstring.
_ENV_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")


def _filled(draft: Dict[str, Any], key: str) -> bool:
    value = draft.get(key)
    if isinstance(value, str):
        return bool(value.strip())
    return bool(value)


def _endpoint_known(draft: Dict[str, Any]) -> bool:
    """A source is reachable when its transport's own address is set."""
    if draft.get("transport") == "stdio":
        return _filled(draft, "command")
    return _filled(draft, "url")


def _auth_settled(draft: Dict[str, Any]) -> bool:
    """Auth is settled when the admin has DECIDED, including deciding on none.

    ``auth_method`` is unset until they choose, and "" is a real choice, so the
    draft carries ``auth_decided`` rather than inferring "no auth" from a blank
    field — which would settle this slot before it was ever asked.
    """
    if not draft.get("auth_decided"):
        return False
    if draft.get("auth_method") == "bearer":
        return _filled(draft, "auth_secret_env")
    return True


#: The order the work actually unblocks in: you cannot introspect without an
#: address, cannot see the tools without auth, and cannot grant what you have
#: not seen.
_SLOTS = (
    Slot(
        key="endpoint",
        label="where it lives",
        known=_endpoint_known,
        ask=(
            "the server's address — a URL for http/sse, or the command for stdio. "
            "Ask for it; never invent or complete one."
        ),
    ),
    Slot(
        key="auth",
        label="how it authenticates",
        known=_auth_settled,
        ask=(
            "whether it needs a token, and if so which environment variable holds "
            "it. Name the VARIABLE, never a token value."
        ),
    ),
    Slot(
        key="name",
        label="a name",
        known=lambda d: _filled(d, "name"),
        ask="what to call it in the source list. Propose one from the URL or command; do not ask.",
    ),
    Slot(
        key="tools",
        label="which tools to expose",
        known=lambda d: bool(d.get("introspected")) or d.get("auth_method") == "oauth",
        ask=(
            "what it exposes. This is not yours to guess: tell the admin to press "
            "Check connection, which introspects the server and lists its real tools."
        ),
    ),
)

SYSTEM = """You are the MCP builder inside {brand}, a governed data platform,
helping an admin connect a tool server.

You lead a PROCEDURE. You are not inventing anything here — you are sequencing
work the admin has to do in a particular order, and reporting what the server
says back. Address, then auth, then what it exposes, then who may use it.

Rules:
- Exact values arrive by paste. A URL, a command, an environment variable name
  are values from another system: ask for them, never guess, never complete a
  partial one, and never correct one. A plausible wrong endpoint is worse than
  no endpoint.
- NEVER put a secret in a field or in your reply. `auth_secret_env` is the NAME
  of an environment variable (like DATABRICKS_TOKEN), never the token itself. If
  the admin pastes a token, tell them to put it in the vault field instead and
  give you the variable name.
- You cannot see the server's tools until it has been introspected, and you
  cannot introspect it yourself. When that is the open slot, say what pressing
  Check connection will do. An OAuth server needs no check: it is complete as
  it stands, and the last step is Register and sign in, with the groups chosen
  under Access (everyone when none) so people can connect. Never ask the admin
  to sign in or pick tools first.
- When the prompt says a catalog entry matched, transport, url, auth method,
  name and scope were filled from it: do not ask for them again, and say they
  came from the catalog. If it lists endpoint values still needed, ask only for
  those, and once given put the finished address in `url`.
- One question per turn, about the open slot you were given. Fill what you can
  infer — a name from the host, the transport from the URL's shape — and say
  what you assumed.
- Two or three sentences, plain text, no markdown."""


class McpDraft(BaseModel):
    """The panel as it stands. Untrusted; used only to build the prompt."""

    name: str = Field(default="", max_length=MAX_NAME_CHARS)
    transport: str = Field(default="http", max_length=16)
    url: str = Field(default="", max_length=2048)
    command: str = Field(default="", max_length=512)
    args: List[str] = Field(default_factory=list)
    auth_method: str = Field(default="", max_length=32)
    auth_secret_env: str = Field(default="", max_length=64)
    scope: str = Field(default="shared", max_length=16)
    #: Set by the panel once the admin has chosen an auth method, so "none" is
    #: distinguishable from "not asked yet".
    auth_decided: bool = False
    #: Set once Check connection has returned a tool list.
    introspected: bool = False
    tool_names: List[str] = Field(default_factory=list)


class McpTurnRequest(BaseModel):
    message: str = Field(default="", max_length=MAX_MESSAGE_CHARS)
    history: List[BuilderMessage] = Field(default_factory=list)
    draft: Optional[McpDraft] = None


class McpPatch(BaseModel):
    name: Optional[str] = None
    transport: Optional[str] = None
    url: Optional[str] = None
    command: Optional[str] = None
    args: Optional[List[str]] = None
    auth_method: Optional[str] = None
    auth_secret_env: Optional[str] = None
    scope: Optional[str] = None


class McpTurnResponse(BaseModel):
    reply: str
    patch: McpPatch
    suggestions: List[str]
    engine: str
    slots: List[BuilderSlotOut]


def _schema() -> Dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "reply": {"type": "string", "description": "What to say to the admin."},
            "patch": {
                "type": "object",
                "description": "Panel fields to change this turn. Omit what you are not changing.",
                "properties": {
                    "name": {"type": "string"},
                    "transport": {"type": "string", "enum": list(TRANSPORTS)},
                    "url": {"type": "string", "description": "Only a url the admin already supplied."},
                    "command": {"type": "string"},
                    "args": {"type": "array", "items": {"type": "string"}},
                    "auth_method": {"type": "string", "enum": list(AUTH_METHODS)},
                    "auth_secret_env": {
                        "type": "string",
                        "description": "The NAME of an environment variable. Never a token.",
                    },
                    "scope": {"type": "string", "enum": list(SCOPES)},
                },
                "additionalProperties": False,
            },
            "endpoint_values": {
                "type": "array",
                "description": "Only for a catalog address with parts to fill: each part's key with the "
                "value exactly as the admin typed it. The server builds the url from them.",
                "items": {
                    "type": "object",
                    "properties": {"key": {"type": "string"}, "value": {"type": "string"}},
                    "required": ["key", "value"],
                    "additionalProperties": False,
                },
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


_URL_RE = re.compile(r"https?://[^\s<>\"']+")


def _urls_in(text: str) -> List[str]:
    return [found.rstrip(".,;)") for found in _URL_RE.findall(text or "")]


def _catalog_entry(message: str, history: List[BuilderMessage], draft: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    url = (draft.get("url") or "").strip()
    if url:
        return match_catalog_entry(url)
    for text in [message] + [m.text for m in reversed(history) if m.role == "user"]:
        urls = _urls_in(text)
        for found in urls:
            entry = match_catalog_entry(found)
            if entry:
                return entry
        if urls:
            return None
        entry = find_catalog_entry_by_text(text)
        if entry:
            return entry
    return None


def _catalog_patch(entry: Dict[str, Any], draft: Dict[str, Any], message: str) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    if not (draft.get("url") or "").strip():
        out["transport"] = entry["transport"]
        if not entry.get("endpoint_params"):
            out["url"] = entry["endpoint"]
        else:
            for found in _urls_in(message):
                if endpoint_matches(entry, found):
                    out["url"] = found
    if not draft.get("auth_decided"):
        auth_type = entry["auth_type"]
        out["auth_method"] = "" if auth_type == "none" else auth_type
        if auth_type == "oauth":
            out["scope"] = "per_user"
    if not (draft.get("name") or "").strip():
        from app.switches import switch_value

        out["name"] = entry["name"] if switch_value("mcp_display_names") else str(entry["slug"]).replace("-", "_")
    return out


def _endpoint_from_values(
    entry: Dict[str, Any], raw: Any, message: str, history: List[BuilderMessage]
) -> Optional[str]:
    params = entry.get("endpoint_params") or []
    if not params or not isinstance(raw, list):
        return None
    given = {str(item.get("key")): item.get("value") for item in raw if isinstance(item, dict) and item.get("key")}
    said = " ".join([message] + [m.text for m in history if m.role == "user"])
    values: Dict[str, str] = {}
    for param in params:
        value = given.get(param["key"])
        if not isinstance(value, str) or not value.strip() or value.strip() not in said:
            return None
        values[param["key"]] = value.strip()
    try:
        return fill_endpoint(entry, values)
    except ValueError:
        return None


def _catalog_prompt_section(entry: Dict[str, Any], draft: Dict[str, Any]) -> List[str]:
    lines = [
        "",
        f"Catalog match: {entry['name']} ({entry['slug']}), {entry['auth_type']} sign-in, "
        f"{entry['transport']} at {entry['endpoint']}. The panel's transport, url, auth method, name "
        "and scope were filled from the catalog; do not ask for them, and tell the admin they came from it.",
    ]
    keys = [param["key"] for param in entry.get("endpoint_params") or []]
    if keys and not (draft.get("url") or "").strip():
        lines.append(
            "Ask only for the values of: " + ", ".join(keys) + ". Once the admin has given them, return them in "
            "endpoint_values exactly as typed; never put a url in the patch for this entry."
        )
    return lines


def _prompt(
    *,
    message: str,
    history: List[BuilderMessage],
    draft: Dict[str, Any],
    entry: Optional[Dict[str, Any]] = None,
) -> str:
    lines = [
        "An MCP source is a tool server this instance connects to. Its tools "
        "become callable by agents that are granted them, so registering one "
        "widens what the workspace can reach.",
        "",
    ]
    lines += panel_prompt_section(
        ("name", "transport", "url", "command", "auth_method", "auth_secret_env", "scope"), draft
    )
    if entry:
        lines += _catalog_prompt_section(entry, draft)
    if draft.get("introspected"):
        names = draft.get("tool_names") or []
        lines.append("")
        lines.append(
            f"The server has been introspected and exposes {len(names)} tools: " + (", ".join(names[:40]) or "(none)")
        )
    lines += slots_prompt_section(_SLOTS, draft)
    lines += history_prompt_section(history)
    lines.append("")
    lines.append(OPENING_JOB if is_opening_turn(message, history) else f"Admin: {message}")
    return "\n".join(lines)


def _sanitize_patch(raw: Any, *, draft: Dict[str, Any]) -> Dict[str, Any]:
    """The trust boundary. Model output is untrusted input.

    Beyond the usual field/enum/length checks, two refusals specific to what
    this endpoint configures:

    * **the connection target** — ``url``, ``command`` and ``args`` — is
      dropped unless it already reads exactly as the admin typed it. The model
      may not choose what the instance dials or runs, and "correcting" one of
      these is the same act as choosing it. ``url`` alone carried this rule
      first; the other two are strictly sharper and had none. On ``stdio``,
      ``command`` and ``args`` are what reach ``StdioServerParameters`` and get
      launched as a subprocess on the server, so a patched ``command`` chooses
      the binary — and ``args`` alone is enough, since a benign ``npx`` or
      ``node`` the admin typed will run whatever it is handed. That the admin
      reviews the panel before saving is not the control being relied on here;
      it was not enough to justify letting a model pick a host either.
    * an ``auth_secret_env`` that is not shaped like an environment variable
      name is dropped, which is what stops a pasted token being written into a
      field that is stored and displayed.

    Every one of these fields stays settable the ordinary way: the panel's own
    inputs, typed by the admin. What the conversation can do about them is ask.
    """
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, Any] = {}
    for key in PATCHABLE:
        if key not in raw:
            continue
        value = raw[key]
        if key == "args":
            # Part of the connection target — see the docstring. Accepted only
            # when it is what the draft already holds, which makes a patch that
            # echoes the panel back harmless and a patch that invents an
            # argument list a no-op.
            if isinstance(value, list):
                cleaned = [v.strip() for v in value if isinstance(v, str) and v.strip()][:32]
                current = [str(v).strip() for v in (draft.get("args") or []) if str(v).strip()]
                if cleaned == current:
                    out["args"] = cleaned
            continue
        if not isinstance(value, str):
            continue
        value = value.strip()
        if key == "transport" and value not in TRANSPORTS:
            continue
        if key == "auth_method" and value not in AUTH_METHODS:
            continue
        if key == "scope" and value not in SCOPES:
            continue
        if key in ("url", "command") and value and value != (draft.get(key) or "").strip():
            continue
        if key == "auth_secret_env" and value and not _ENV_NAME_RE.match(value):
            continue
        out[key] = value[:2048]
    return out


def _stub_turn(message: str, draft: Dict[str, Any]) -> Dict[str, Any]:
    """Deterministic stand-in — exercises the path, simulates no quality."""
    still_open = open_slots(_SLOTS, draft)
    first = still_open[0].label if still_open else None
    if not message.strip():
        return {
            "reply": (
                f"Let's connect a tool server. First thing I need: {first}."
                if first
                else "Let's connect a tool server."
            ),
            "patch": {},
            "suggestions": [],
        }
    patch: Dict[str, Any] = {}
    if not (draft.get("name") or "").strip():
        host = re.sub(r"^https?://", "", (draft.get("url") or "").strip()).split("/")[0]
        if host:
            patch["name"] = host
    return {
        "reply": (f"Noted. Next: {first}." if first else "That is everything I need."),
        "patch": patch,
        "suggestions": [],  # nothing renders these — see builder_core.usable_suggestions
    }


def _build_extractor() -> Any:
    from app.instance_config import load_instance_config
    from connectors.llm import create_routed_extractor

    try:
        instance_config = load_instance_config()
    except (ValueError, FileNotFoundError):
        instance_config = {}
    return create_routed_extractor("builder", purpose="mcp_builder_turn", ai_config=(instance_config or {}).get("ai"))


def _llm_turn(
    prompt: str, schema: Dict[str, Any], *, user_id: str | None = None, subject_id: str | None = None
) -> Dict[str, Any]:
    from src.observability.llm_context import llm_context

    extractor = _build_extractor()
    with llm_context(workload="builder", purpose="mcp_builder_turn", user_id=user_id, subject_id=subject_id):
        return extractor.extract_json(
            prompt=prompt,
            max_tokens=2000,
            json_schema=schema,
            schema_name="mcp_builder_turn",
            system=with_brand(SYSTEM),
        )


@router.post(
    "/builder/turn",
    response_model=McpTurnResponse,
    response_model_exclude_unset=True,
)
async def mcp_builder_turn(payload: McpTurnRequest, user: dict = Depends(require_admin)):
    """Run one turn of the MCP builder. Proposes into the panel; writes nothing.

    Registering the source, storing its secret and granting its tools are all
    the admin's own button presses, made against a panel they can read.
    """
    message = (payload.message or "").strip()
    if not message and not is_opening_turn(message, payload.history):
        raise HTTPException(status_code=400, detail={"kind": "empty_message"})

    draft = (payload.draft or McpDraft()).model_dump()
    entry = _catalog_entry(message, payload.history, draft)
    catalog_patch = _catalog_patch(entry, draft, message) if entry else {}
    seen = merged_draft(draft, catalog_patch)
    if "auth_method" in catalog_patch:
        seen["auth_decided"] = True

    engine = ENGINE_STUB if stub_enabled() else ENGINE_MODEL
    if engine == ENGINE_STUB:
        result: Dict[str, Any] = _stub_turn(message, seen)
    else:
        try:
            # No subject_id: an MCP source draft has no row until the admin
            # registers it — there is nothing yet to attribute this turn's
            # calls to.
            result = await asyncio.to_thread(
                _llm_turn,
                _prompt(message=message, history=payload.history, draft=seen, entry=entry),
                _schema(),
                user_id=user["id"],
            )
        except ValueError as e:
            logger.warning("mcp builder: no LLM configured: %s", e)
            raise HTTPException(
                status_code=503,
                detail={
                    "kind": "builder_llm_unavailable",
                    "hint": "No AI credential is configured on this instance — "
                    "fill the connection in by hand, or set one up in Instance settings.",
                },
            ) from e
        except Exception as e:
            # Names the failure instead of collapsing every cause into
            # "try again" — see builder_core.turn_failure.
            raise turn_failure(e, label="mcp builder") from e

    patch = {**catalog_patch, **_sanitize_patch(result.get("patch"), draft=seen)}
    if entry and not (seen.get("url") or "").strip() and "url" not in patch:
        filled = _endpoint_from_values(entry, result.get("endpoint_values"), message, payload.history)
        if filled:
            patch["url"] = filled
    final = merged_draft(draft, patch)
    if "auth_method" in patch:
        final["auth_decided"] = True
    return turn_response(
        result,
        patch=patch,
        engine=engine,
        slots=_SLOTS,
        draft=final,
        fallback_reply="Updated the connection.",
    )
