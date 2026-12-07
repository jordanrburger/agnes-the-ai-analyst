"""Readable approval cards for every OTHER artifact tool (TEAG-374).

:mod:`app.chat.approval_preview` gives the three writes whose decision is
"is this text right" (comment, reply, publish a version) a full preview.
Every other artifact tool that can raise an approval — share, unshare,
trash, delete forever, password, settings, webhooks, watch channels,
decisions, design systems, … — used to put the raw tool name and a block of
JSON in front of the person deciding. This module turns those calls into an
``action`` preview: a headline ("Share an artifact"), one plain sentence
("Agnes wants to **share** *Q3 board deck* with Finance as Editor."), and a
list of labelled facts, one per argument the call carries, in words.

The same rules as the write preview hold:

- The artifact's title and reader link come from the registry, resolved for
  the session's effective identity under the write route's own predicate
  (:func:`approval_preview._resolve_artifact`) — never from the model's
  arguments. An artifact the session cannot open is "an artifact you cannot
  open".
- Every argument the call carries is on the card. Each tool's arguments have
  a labelled rendering below; anything else (a newer server's parameter) is
  still shown as "Also sets <name>: <value>". A guard test introspects each
  tool's input schema and fails when a parameter has no label.
- The raw arguments stay behind the card's "Technical details" disclosure;
  this is a reading aid, the arguments remain the truth of what will run.
- Every string reaches the DOM as a text node (``approval_preview.js``).

Secrets are never repeated: a link password is shown as "set (hidden)", and
:func:`mask_secret_arguments` blanks it in the visible ``command`` too, so
neither the card, the pending-approval replay nor the Slack nudge carries it.
"""

from __future__ import annotations

from app.instance_config import get_instance_brand_short, with_brand
import json
import logging
import re
from collections.abc import Callable
from typing import Any

from pydantic import TypeAdapter, ValidationError

logger = logging.getLogger(__name__)

#: Header copy for an action card, replacing the engine's "This tool is not
#: marked read-only…". Fixed text: the Slack nudge posts the reason as live
#: mrkdwn, so nothing model- or registry-derived may ever go here.
ACTION_APPROVAL_REASON = "Nothing changes until you allow it."

#: The bound on one fact's value (a URL, an instruction, a list of emails).
FACT_VALUE_MAX_CHARS = 500
#: A new artifact's body on the card is an excerpt, like a version's.
CREATE_BODY_MAX_CHARS = 20_000
#: At most this many items of a list are named (the rest counted).
MAX_LISTED = 10

MASKED = "(hidden)"

_UNREADABLE = "an artifact you cannot open"

_ROLE = {
    "read": "Reader",
    "reader": "Reader",
    "contribute": "Commenter",
    "commenter": "Commenter",
    "manage": "Editor",
    "editor": "Editor",
}
_ROLE_MEANING = {
    "Reader": "Reader (can open and read it)",
    "Commenter": "Commenter (can read and comment)",
    "Editor": "Editor (can also publish versions, change settings and moderate comments)",
}
_OUTCOME = {"accepted": "Accepted", "rejected": "Rejected", "deferred": "Deferred"}


# ── small value helpers ─────────────────────────────────────────────────────


def _bounded(value: str) -> str:
    value = value.strip()
    if len(value) > FACT_VALUE_MAX_CHARS:
        return value[:FACT_VALUE_MAX_CHARS].rstrip() + "…"
    return value


def _str(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return _bounded(value.strip())
    return None


def _pick(mapping: dict[str, str], value: Any) -> str | None:
    """``mapping[value]`` for a known string, else ``None`` — never raises
    on a model-supplied list or dict."""
    return mapping.get(value) if isinstance(value, str) else None


def _int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _on_off(value: Any) -> str | None:
    if isinstance(value, bool):
        return "On" if value else "Off"
    return None


def _yes_no(value: Any) -> str | None:
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return None


def _as_bool(value: Any) -> bool | None:
    if value is None:
        return None
    try:
        return TypeAdapter(bool).validate_python(value)
    except ValidationError:
        return None


def _as_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return TypeAdapter(int).validate_python(value)
    except ValidationError:
        return None


def _list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [" ".join(v.split()) for v in value if isinstance(v, str) and v.strip()]


def _names(items: list[str]) -> str:
    shown = items[:MAX_LISTED]
    text = ", ".join(shown)
    if len(items) > MAX_LISTED:
        text += f" and {len(items) - MAX_LISTED} more"
    return _bounded(text)


def _raw(value: Any) -> str:
    """A value the card has no wording for, shown as it is (JSON for
    anything but a string) and bounded."""
    if isinstance(value, str):
        return _bounded(value)
    try:
        return _bounded(json.dumps(value, default=str))
    except (TypeError, ValueError):
        return _bounded(str(value))


def _duration(seconds: int) -> str:
    if seconds <= 0:
        return "No minimum"
    if seconds % 3600 == 0:
        h = seconds // 3600
        return f"{h} hour" + ("s" if h != 1 else "")
    if seconds % 60 == 0:
        m = seconds // 60
        return f"{m} minute" + ("s" if m != 1 else "")
    return f"{seconds} seconds"


# ── the context one action is described in ──────────────────────────────────


class _Ctx:
    """The call's arguments plus what the server vouches for, and the
    sentence / facts being built."""

    def __init__(self, tool: str, args: dict, user: Any) -> None:
        self.tool = tool
        self.args = args
        self.user = user
        self.used: set[str] = set()
        self.facts: list[dict] = []
        self.parts: list[dict] = []
        self.warnings: list[str] = []
        self.refusals: list[str] = []
        self.notes: list[str] = []
        self.headline: str | None = None
        self.body: dict | None = None
        self.source: dict | None = None
        self.queries: list[dict] = []
        self.queries_omitted = 0
        self.artifact: dict | None = None
        self.level: str | None = None
        self.readable = False
        self.artifact_title: str | None = None
        self.artifact_url: str | None = None

    # arguments
    def get(self, name: str) -> Any:
        self.used.add(name)
        return self.args.get(name)

    def has(self, name: str) -> bool:
        return name in self.args and self.args[name] is not None

    # building blocks
    def text(self, text: str) -> None:
        self.parts.append({"text": text})

    def strong(self, text: str) -> None:
        self.parts.append({"text": text, "strong": True})

    def quoted(self, text: str) -> None:
        """Author- or model-written text inside the sentence — its own part,
        so it stays a text node and reads as a quotation."""
        self.parts.append({"text": "“"})
        self.parts.append({"text": text, "quote": True})
        self.parts.append({"text": "”"})

    def target(self) -> None:
        if self.readable and self.artifact_title:
            self.parts.append({"text": self.artifact_title, "em": True, "href": self.artifact_url})
        else:
            self.parts.append({"text": _UNREADABLE})

    def fact(self, label: str, value: str | None) -> None:
        if value:
            self.facts.append({"label": label, "value": value})

    def warn(self, text: str) -> None:
        """A real risk the approver should weigh (irreversible, public,
        data leaving the instance)."""
        self.warnings.append(text)

    def refuse(self, reason: str) -> None:
        """The call as made will fail even if allowed — said so the approver
        denies it and asks again instead of allowing a dead call."""
        self.refusals.append(reason)

    def manages(self) -> bool:
        """Owner, manager or admin of the resolved artifact — the level the
        webhook routes require, so only they see a webhook's address."""
        return self.level in ("manage", "owner", "admin")

    def note(self, text: str) -> None:
        self.notes.append(text)


def _resolve(ctx: _Ctx, name: str = "artifact_id") -> None:
    from app.chat import approval_preview as ap

    ctx.used.add(name)
    artifact, level = ap._resolve_artifact(ctx.args.get(name), ctx.user)
    ctx.artifact, ctx.level = artifact, level
    ctx.readable = artifact is not None
    if artifact:
        title = artifact.get("title")
        ctx.artifact_title = str(title) if title else None
        ctx.artifact_url = ap._reader_url(artifact)


def _other_artifact_label(ctx: _Ctx, ref: Any) -> str | None:
    """The title of a SECOND artifact (a related link's target), under the
    same readability rule; otherwise the reference as given."""
    from app.chat import approval_preview as ap

    artifact, _level = ap._resolve_artifact(ref, ctx.user)
    if artifact and artifact.get("title"):
        return _bounded(str(artifact["title"]))
    if isinstance(ref, str) and ref.strip():
        return f"{_bounded(ref.strip())} (you cannot open it, or it does not exist)"
    return None


def _thread_label(ctx: _Ctx, thread_id: Any) -> str | None:
    if not ctx.artifact or not isinstance(thread_id, str) or not thread_id.strip():
        return None
    from app.chat import approval_preview as ap

    return ap._thread_label(ap._load_thread(ctx.artifact, ctx.user, ctx.level, thread_id.strip()))


def _host(url: Any) -> str | None:
    """The host of an outside address, for the sentence; the full URL is a
    fact of its own."""
    if not isinstance(url, str) or not url.strip():
        return None
    from urllib.parse import urlsplit

    try:
        host = urlsplit(url.strip()).hostname
    except ValueError:
        host = None
    return _bounded(host) if host else None


def _actor(ctx: _Ctx) -> Any:
    from app.api.artifacts import _actor as route_actor

    return route_actor(ctx.user, level=ctx.level)


def _decision_title(ctx: _Ctx, decision_id: Any) -> str | None:
    """A decision's title, through the service's own read (every reader of
    the artifact may list decisions)."""
    if not ctx.artifact or not isinstance(decision_id, str) or not decision_id.strip():
        return None
    try:
        from src.artifacts.service import service

        row = service().decisions.get_decision(
            actor=_actor(ctx), artifact_id=str(ctx.artifact["id"]), decision_id=decision_id.strip()
        )
        title = row.get("title") if isinstance(row, dict) else None
        return _bounded(str(title)) if title else None
    except Exception:
        logger.debug("action approval preview: decision lookup failed", exc_info=True)
        return None


def _webhook_url(ctx: _Ctx, webhook_id: Any) -> str | None:
    """A webhook's address — only for someone who manages the artifact, the
    same level the webhook routes require."""
    if not ctx.artifact or not ctx.manages() or not isinstance(webhook_id, str) or not webhook_id.strip():
        return None
    try:
        from src.artifacts.service import service

        for hook in service().list_webhooks(str(ctx.artifact["id"])):
            if str(hook.get("id")) == webhook_id.strip() and hook.get("url"):
                return _bounded(str(hook["url"]))
    except Exception:
        logger.debug("action approval preview: webhook lookup failed", exc_info=True)
    return None


def _user_id(user: Any) -> str | None:
    if isinstance(user, dict):
        value = user.get("id")
        return str(value) if value else None
    return None


def _group_target(ctx: _Ctx, ref: Any) -> Any | None:
    uid = _user_id(ctx.user)
    if not uid or not isinstance(ref, str) or not ref.strip():
        return None
    try:
        from app.auth.access import is_user_admin
        from app.services.library_sharing import share_targets
        from src.group_refs import AmbiguousGroup, match_group

        targets = {t.id: t for t in share_targets(uid, is_admin=is_user_admin(uid))}
        try:
            return targets.get(match_group(ref.strip(), [t.as_dict() for t in targets.values()]) or "")
        except AmbiguousGroup:
            return None
    except Exception:
        logger.debug("action approval preview: group lookup failed", exc_info=True)
        return None


def _group_label(ctx: _Ctx, ref: Any) -> str | None:
    """A group id or name as the person knows it: its name when it is one
    of the audiences they may share into (the Share dialog's own list),
    otherwise the reference as given. Only a plain user row is looked up —
    a scoped agent sees the reference."""
    if not isinstance(ref, str) or not ref.strip():
        return None
    target = _group_target(ctx, ref)
    return _bounded((target.name if target else None) or ref.strip())


def _user_label(ctx: _Ctx, user_id: Any) -> str | None:
    """A user id as an email — only for an admin, who can list users
    anyway; anyone else sees the id."""
    if not isinstance(user_id, str) or not user_id.strip():
        return None
    uid = _user_id(ctx.user)
    if uid:
        try:
            from app.auth.access import is_user_admin
            from src.repositories import users_repo

            if is_user_admin(uid):
                row = users_repo().get_by_id(user_id.strip())
                if row and row.get("email"):
                    return _bounded(str(row["email"]))
        except Exception:
            logger.debug("action approval preview: user lookup failed", exc_info=True)
    return "another account (its id is in Technical details)"


def _version_suffix(ctx: _Ctx, name: str) -> None:
    n = _int(ctx.get(name))
    if n is not None:
        ctx.text(f" (version {n})")


# ── per-tool descriptions ───────────────────────────────────────────────────
#
# Each describer fills the sentence (after "<brand> wants to ") and the facts.
# It must READ every argument it renders through ``ctx.get`` so the generic
# "Also sets" fallback skips exactly those.


def _access_end(value: Any) -> str | None:
    if value is None or (isinstance(value, str) and value.strip().lower() == "none"):
        return "No end date"
    return _str(value)


_DATA_OUTCOME_WORDS = {
    "will_see_data": "will see the data",
    "needs_data_approval": "needs data approval",
    "blocked": "data is blocked for everyone",
    "not_possible": "no active account",
}


def _blocker_words(blockers: list[dict]) -> str:
    words = {
        "account": "the service account is not available",
        "everyone": "Everyone",
        "public_link": "the public link",
        "owner": "the owner",
    }
    return ", ".join(_bounded(str(b.get("name") or words.get(str(b.get("kind")), "other access"))) for b in blockers)


def _share_outcome(ctx: _Ctx, raw_group: Any, people: list[str], level: Any) -> None:
    artifact = ctx.artifact
    if not artifact or artifact.get("data_mode") != "shared" or not _user_id(ctx.user) or not (people or raw_group):
        return
    from fastapi import HTTPException

    try:
        from app.api.mcp.foundation_tools import _NO_END_ARG, _access_end_arg, _artifact_share_body
        from app.api.sharing import ShareOutcomeRequest, _artifact_levels, _share_users, share_outcome
        from app.artifacts.access import normalize_level
        from app.services.library_sharing import current_share_group_ids

        artifact_id = str(artifact["id"])
        target = _group_target(ctx, raw_group)
        group = target.id if target else None
        state = {
            "users": _share_users(artifact_id),
            "group_ids": sorted(current_share_group_ids("artifact", artifact_id)),
            "levels": _artifact_levels(artifact_id),
        }
        given, end = _access_end_arg("ends_at", ctx.args.get("ends_at"))
        body = _artifact_share_body(
            state,
            group,
            [p for p in people if "@" in p],
            normalize_level(level) if isinstance(level, str) else None,
            end_value=end if given else _NO_END_ARG,
        )
        if not body:
            return
        answer = share_outcome(artifact_id, ShareOutcomeRequest(**body), dict(ctx.user), metered=False)
    except HTTPException as exc:
        if exc.status_code != 404:
            ctx.note("Who would get the live data could not be checked.")
        return
    except Exception:
        logger.debug("action approval preview: share outcome failed", exc_info=True)
        ctx.note("Who would get the live data could not be checked.")
        return
    named = {p.strip().lower() for p in people}
    shown = [p for p in answer["people"] if str(p.get("email") or "").lower() in named]
    ctx.fact(
        "Live data",
        "; ".join(
            f"{_bounded(str(p['email']))}: {_DATA_OUTCOME_WORDS[p['data']]}"
            for p in shown
            if p["data"] in _DATA_OUTCOME_WORDS
        ),
    )
    skipped = [p for p in shown if p["disposition"] == "skip" and p["user_id"]]
    if skipped and ctx.args.get("skip_uncovered") is not True:
        ctx.refuse("the artifact's live-data account may not serve " + _names([str(p["email"]) for p in skipped]))
    if answer["refused"] == "audience_exceeded":
        ctx.refuse("the artifact's live-data account may not serve " + _blocker_words(answer["blockers"]))
    elif answer["blockers"]:
        ctx.warn("The live data stays blocked for everyone because of " + _blocker_words(answer["blockers"]) + ".")


def _share(ctx: _Ctx) -> None:
    _resolve(ctx)
    raw_group = ctx.get("group_id")
    group = _group_label(ctx, raw_group)
    everyone = isinstance(raw_group, str) and raw_group.strip().lower() == "everyone"
    if group and group.lower().startswith("everyone"):
        everyone = True
    people = _list(ctx.get("users"))
    level = ctx.get("level")
    end_only = level is None and ctx.has("ends_at")
    role = None if end_only else "Reader" if level is None else _pick(_ROLE, level)
    who = []
    if group:
        who.append("everyone signed in" if everyone else group)
    if people:
        who.append(people[0] if len(people) == 1 else f"{len(people)} people")
    if end_only:
        ctx.strong("set when access")
        ctx.text(" to ")
        ctx.target()
        ctx.text(" ends")
        if who:
            ctx.text(" for " + " and ".join(who))
    else:
        ctx.strong("share")
        ctx.text(" ")
        ctx.target()
        if who:
            ctx.text(" with " + " and ".join(who))
        if role:
            ctx.text(f" as {role}")
    ctx.fact("Group", "Everyone signed in" if everyone else group)
    ctx.fact("People", _names(people) if people else None)
    if not end_only:
        ctx.fact("Role", _pick(_ROLE_MEANING, role) if role else _raw(level))
    elif people or (group and not everyone):
        ctx.note("People or groups named who cannot open it yet get Reader access.")
    if ctx.has("ends_at"):
        ends_at = ctx.get("ends_at")
        ctx.fact("Access ends", _access_end(ends_at) or _raw(ends_at))
    _share_outcome(ctx, raw_group, people, level)
    if ctx.get("skip_uncovered") is True:
        ctx.note("People whom the artifact's live-data account may not serve are left out; the rest is saved.")
    if level is None and not end_only:
        ctx.note("Anyone named who already has a role keeps it.")
    if everyone and not end_only:
        ctx.warn("Everyone signed in will be able to open it.")
    elif everyone and _access_end(ctx.args.get("ends_at")) == "No end date":
        ctx.warn("Everyone signed in keeps access with no end date.")
    if not group and not people:
        ctx.refuse("it names nobody to share with")


def _unshare(ctx: _Ctx) -> None:
    _resolve(ctx)
    group = _group_label(ctx, ctx.get("group_id"))
    people = _list(ctx.get("users"))
    ctx.strong("stop sharing")
    ctx.text(" ")
    ctx.target()
    who = []
    if group:
        who.append(group)
    if people:
        who.append(people[0] if len(people) == 1 else f"{len(people)} people")
    if who:
        ctx.text(" with " + " and ".join(who))
    ctx.fact("Group", group)
    ctx.fact("People", _names(people) if people else None)
    ctx.note("They lose this access right away; access they have through another group stays.")


def _password(ctx: _Ctx) -> None:
    _resolve(ctx)
    clear = ctx.get("clear") is True
    has_password = ctx.get("password") is not None
    if clear:
        ctx.headline = "Remove the link password"
        ctx.strong("remove the password")
        ctx.text(" from the public link of ")
    else:
        ctx.headline = "Set a link password"
        ctx.strong("set a password")
        ctx.text(" on the public link of ")
    ctx.target()
    if has_password:
        ctx.fact("Password", "Set (hidden here)")
    if clear and has_password:
        ctx.refuse("it both sets and removes a password")
    elif not clear and not has_password:
        ctx.refuse("it gives no password")
    elif not clear and ctx.artifact and ctx.artifact.get("visibility") not in (None, "public"):
        ctx.refuse("only a public link can have a password, and this artifact's link is not public")


def _rotate_link(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("replace the share link")
    ctx.text(" of ")
    ctx.target()
    ctx.warn("Everyone holding the current link loses access through it; only the new link will work.")


def _trash(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("move")
    ctx.text(" ")
    ctx.target()
    ctx.strong(" to the trash")
    ctx.note("Its link stops working until it is restored from the trash.")


def _review_trash_title(ref: str, user: Any) -> str:
    if user is None:
        return _UNREADABLE
    try:
        from app.artifacts import access
        from src.repositories import artifacts_repo

        artifact = artifacts_repo().get(ref)
        if not artifact or access.effective_level(user, artifact) is None:
            return _UNREADABLE
        return str(artifact.get("title") or ref)
    except Exception:
        logger.exception("approval card: could not resolve %s", ref)
        return _UNREADABLE


def _review_trash(ctx: _Ctx) -> None:
    raw = ctx.get("ids")
    ids = [value for value in raw if isinstance(value, str)] if isinstance(raw, list) else []
    if ctx.get("dry_run") is True:
        ctx.strong("check")
        ctx.text(f" which of {len(ids)} artifacts could be moved to the trash, without moving any")
    else:
        ctx.strong("move")
        ctx.text(f" {len(ids)} artifacts")
        ctx.strong(" to the trash")
        ctx.note("Each one moves only if you may edit it; their links stop working until they are restored.")
    titles = [_review_trash_title(ref, ctx.user) for ref in ids[:MAX_LISTED]]
    ctx.fact("Artifacts", _names(titles + ids[MAX_LISTED:]))


def _restore(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("restore")
    ctx.text(" ")
    ctx.target()
    ctx.text(" from the trash")


def _purge(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("permanently delete")
    ctx.text(" ")
    ctx.target()
    ctx.text(" and every version of it")
    ctx.warn("This can't be undone.")
    if ctx.get("confirm") is not True:
        ctx.refuse("it doesn't confirm the permanent delete")


def _version_delete(ctx: _Ctx) -> None:
    _resolve(ctx)
    n = _int(ctx.get("number"))
    ctx.strong(f"delete version {n}" if n is not None else "delete a version")
    ctx.text(" of ")
    ctx.target()
    ctx.warn("This can't be undone.")


def _pin_head(ctx: _Ctx) -> None:
    _resolve(ctx)
    n = _int(ctx.get("version"))
    if n is None:
        ctx.strong("show the latest version")
        ctx.text(" of ")
        ctx.target()
        ctx.text(" again")
        ctx.note("Its link will follow every new version.")
    else:
        ctx.strong(f"pin version {n}")
        ctx.text(" of ")
        ctx.target()
        ctx.note(f"Its link will keep showing version {n} until it is unpinned.")


_VISIBILITY = {"public": "Anyone with the link, without signing in", "instance": "Signed-in people only"}
#: Reader-menu item keys, as the menu labels them.
_READER_MENU = {
    "copy_link": "Copy link",
    "comment": "Comment",
    "present": "Present",
    "versions": "Versions",
    "markdown": "Markdown export",
    "xlsx": "xlsx download",
    "nearby": "Nearby artifacts",
    "chat": "Chat",
    "copy_for_ai": "Copy for AI",
    "about": "About",
}

_SETTINGS: list[tuple[str, str, Callable[[Any], str | None]]] = [
    ("title", "Title", _str),
    (
        "status",
        "Status",
        lambda v: _pick({"final": "Final (no new versions or comments until set back to draft)", "draft": "Draft"}, v),
    ),
    (
        "brain",
        "Add to the Brain",
        lambda v: ("Yes, as a Brain Artifact" if v else "No") if isinstance(v, bool) else None,
    ),
    ("brain_description", "What the Brain shows about it", _str),
    (
        "visibility",
        "Who can open it",
        lambda v: _pick(_VISIBILITY, v),
    ),
    (
        "instance_audience",
        "Signed-in audience",
        lambda v: _pick({"everyone": "Everyone signed in", "shared": "Only the groups and people it's shared with"}, v),
    ),
    ("comments_open", "Anyone who can open it may comment", _on_off),
    ("comments_visible", "Comments visible to everyone who can open it", _on_off),
    ("form_responses", "Readers can send answers through forms", _on_off),
    (
        "reader_menu",
        "Reader menu",
        lambda v: ("Shown" if v else "Hidden") if isinstance(v, bool) else None,
    ),
    (
        "reader_menu_hidden",
        "Hidden reader-menu items",
        lambda v: (
            (_names([_READER_MENU.get(k, k) for k in _list(v)]) if _list(v) else "None (show everything)")
            if isinstance(v, list)
            else None
        ),
    ),
    ("readership_enabled", "Record who opens it", _on_off),
    ("live_cursors", "Live cursors", _on_off),
    (
        "presentation",
        "Presentation mode",
        lambda v: _pick({"off": "Off", "available": "Available", "start": "Opens straight into presentation"}, v),
    ),
    (
        "open_as",
        "Opens in",
        lambda v: _pick({"viewer": get_instance_brand_short(), "full_page": "Full page"}, v),
    ),
    ("expires_at", "Valid until", lambda v: "No date" if v == "none" else _str(v)),
    ("everyone_ends_at", "Access for Everyone ends", _access_end),
    ("public_link_ends_at", "Public link works until", _access_end),
    (
        "expiry_reminder_days",
        "Expiry reminder",
        lambda v: (
            "Off"
            if v in (0, "0", "off")
            else "Instance default"
            if v == "default"
            else f"{_int(v)} days before"
            if _int(v) is not None
            else None
        ),
    ),
    ("expiry_remind_editors", "Also remind Editors", _on_off),
    ("expiry_reminder_agent_id", "Reminder summary goes to agent", lambda v: "None" if v == "none" else _str(v)),
    ("chat_enabled", "Chat on this artifact", _on_off),
    ("chat_agent", "Chat agent", lambda v: "None" if v == "none" else _str(v)),
    (
        "chat_suggested_questions",
        "Suggested questions",
        lambda v: (" · ".join(_list(v)[:MAX_LISTED]) or "None") if isinstance(v, list) else None,
    ),
]


def _settings(ctx: _Ctx) -> None:
    _resolve(ctx)
    changes = [(name, label, fmt) for name, label, fmt in _SETTINGS if ctx.has(name)]
    ctx.strong("change the settings" if changes else "read the settings")
    ctx.text(" of ")
    ctx.target()
    for name, label, fmt in changes:
        value = ctx.get(name)
        ctx.fact(label, fmt(value) or _raw(value))
    if ctx.args.get("visibility") == "public":
        ctx.warn("Anyone with the link will be able to open it, without signing in.")
    if ctx.args.get("instance_audience") == "everyone":
        ctx.warn("Everyone signed in will be able to open it.")


_DATA_MODE = {
    "none": "Off",
    "shared": "On, everyone sees the same refreshed data",
    "viewer": "On, each reader sees their own data",
}


_DATA_SETTING_NAMES = (
    "data_mode",
    "data_identity_user_id",
    "refresh_min_interval_s",
    "remote_allowed",
    "public_snapshot_allowed",
)


def _data_settings(ctx: _Ctx) -> None:
    _resolve(ctx)
    changing = any(ctx.has(n) for n in (*_DATA_SETTING_NAMES, "certified_locks"))
    ctx.strong("change the live-data settings" if changing else "read the live-data settings")
    ctx.text(" of ")
    ctx.target()
    _data_settings_facts(ctx, ctx.get, "Live data")
    _version_locks(ctx, ctx.get("certified_locks"))


def _version_locks(ctx: _Ctx, choices: Any) -> None:
    from app.chat.approval_preview import version_lock_facts

    if not isinstance(choices, dict):
        return
    facts, warnings = version_lock_facts({str(n)[:64]: v for n, v in choices.items() if isinstance(v, bool)})
    ctx.facts.extend(facts)
    for text in warnings:
        ctx.warn(text)


def _data_settings_facts(ctx: _Ctx, get: Callable[[str], Any], mode_label: str) -> None:
    mode = get("data_mode")
    if mode is not None:
        ctx.fact(mode_label, _pick(_DATA_MODE, mode) or _raw(mode))
    ctx.fact("Queries run as", _user_label(ctx, get("data_identity_user_id")))
    interval = _as_int(get("refresh_min_interval_s"))
    if interval is not None:
        ctx.fact("Minimum time between refreshes", _duration(interval))
    remote = _as_bool(get("remote_allowed"))
    ctx.fact("May query tables that aren't stored on this server", None if remote is None else _yes_no(remote))
    public = _as_bool(get("public_snapshot_allowed"))
    ctx.fact("People on the public link see the data", None if public is None else _yes_no(public))
    if public is True:
        ctx.warn("People who open the public link without signing in will see this data.")


def _refresh(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("refresh the live data")
    ctx.text(" of ")
    ctx.target()


def _set_cover(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("set the cover image")
    ctx.text(" of ")
    ctx.target()
    image = ctx.get("image")
    if isinstance(image, str) and image.strip():
        if image.strip().lower().startswith(("http://", "https://")):
            ctx.fact("Image", _bounded(image.strip()))
        else:
            ctx.fact("Image", f"Uploaded image data ({max(1, len(image) * 3 // 4 // 1024)} KB)")
    ctx.fact("Format", _str(ctx.get("mime")))
    ctx.note("It shows in link previews and library tiles.")


def _clear_cover(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("remove the cover image")
    ctx.text(" of ")
    ctx.target()


def _set_summary(ctx: _Ctx) -> None:
    _resolve(ctx)
    n = _int(ctx.get("number"))
    ctx.strong("set the summary and keywords")
    ctx.text(f" of version {n} of " if n is not None else " of the current version of ")
    ctx.target()
    summary = _str(ctx.get("summary"))
    if ctx.get("clear_summary") is True:
        ctx.fact("Summary", "Removed")
        ctx.fact("Also passed as the summary", summary)
    else:
        ctx.fact("Summary", summary)
    keywords = ctx.get("keywords")
    if isinstance(keywords, list):
        ctx.fact("Keywords", _names(_list(keywords)) if _list(keywords) else "None")


def _suggest_summary(ctx: _Ctx) -> None:
    _resolve(ctx)
    n = _int(ctx.get("number"))
    apply = ctx.get("apply") is True
    ctx.strong("draft a summary and keywords")
    ctx.text(" for ")
    ctx.target()
    if n is not None:
        ctx.text(f" (version {n})")
    ctx.fact("Applied to the version", "Yes, right away" if apply else "No, only suggested")


def _tag(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("change your private tags")
    ctx.text(" on ")
    ctx.target()
    add, remove = _list(ctx.get("add")), _list(ctx.get("remove"))
    tags = ctx.get("tags")
    ctx.fact("Add", _names(add) if add else None)
    ctx.fact("Remove", _names(remove) if remove else None)
    if isinstance(tags, list):
        ctx.fact("Replace all tags with", _names(_list(tags)) if _list(tags) else "No tags")
    ctx.note("Only you see these tags.")


def _link_add(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("link")
    ctx.text(" ")
    ctx.target()
    ctx.text(" to a related artifact")
    ctx.fact("Related artifact", _other_artifact_label(ctx, ctx.get("target")))


def _link_remove(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("unlink")
    ctx.text(" a related artifact from ")
    ctx.target()
    ctx.fact("Related artifact", _other_artifact_label(ctx, ctx.get("target")))


def _comment_delete(ctx: _Ctx) -> None:
    _resolve(ctx)
    label = _thread_label(ctx, ctx.get("thread_id"))
    ctx.strong("delete the comment")
    if label:
        ctx.text(" ")
        ctx.quoted(label)
    ctx.text(" on ")
    ctx.target()
    ctx.text(" and its replies")
    ctx.warn("This can't be undone.")


def _comment_status(ctx: _Ctx) -> None:
    _resolve(ctx)
    label = _thread_label(ctx, ctx.get("thread_id"))
    status = ctx.get("status")
    verb = (
        _pick(
            {"addressed": "mark the comment", "dismissed": "dismiss the comment", "open": "reopen the comment"}, status
        )
        or "change the status of the comment"
    )
    ctx.strong(verb)
    if label:
        ctx.text(" ")
        ctx.quoted(label)
    if status == "addressed":
        ctx.strong(" as addressed")
    ctx.text(" on ")
    ctx.target()
    n = _int(ctx.get("addressed_in_version"))
    ctx.fact("Addressed in", f"Version {n}" if n is not None else None)
    ctx.fact("Note", _str(ctx.get("note")))


def _decision_fields(ctx: _Ctx) -> None:
    ctx.fact("Title", _str(ctx.get("title")))
    ctx.fact("Statement", _str(ctx.get("statement")))
    ctx.fact("Rationale", _str(ctx.get("rationale")))
    outcome = ctx.get("outcome")
    if outcome is not None:
        ctx.fact("Outcome", _pick(_OUTCOME, outcome) or _raw(outcome))
    name = _str(ctx.get("decided_by_name"))
    account = _user_label(ctx, ctx.get("decided_by_user_id"))
    ctx.fact("Decided by", name or account)
    if name and account:
        ctx.fact("Linked account", account)
    ctx.fact("Decided on", _str(ctx.get("decided_at")))
    ctx.fact("Page", _str(ctx.get("page_id")))
    if ctx.get("clear_page") is True:
        ctx.fact("Removes the page", "yes")
    if ctx.get("clear_version") is True:
        ctx.fact("Removes the revision", "yes")
    n = _int(ctx.get("version_number"))
    ctx.fact("Version", str(n) if n is not None else None)
    threads = _list(ctx.get("source_thread_ids"))
    if threads:
        ctx.fact("Based on comments", f"{len(threads)} comment" + ("s" if len(threads) != 1 else ""))
    supersedes = ctx.get("supersedes_id")
    if _str(supersedes):
        ctx.fact("Replaces the decision", _decision_title(ctx, supersedes) or "an earlier decision")


def _decision_add(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("record a decision")
    ctx.text(" on ")
    ctx.target()
    if not ctx.has("outcome"):
        ctx.fact("Outcome", "Accepted")
    _decision_fields(ctx)


def _decision_update(ctx: _Ctx) -> None:
    _resolve(ctx)
    current = _decision_title(ctx, ctx.get("decision_id"))
    ctx.strong("edit the decision")
    if current:
        ctx.text(" ")
        ctx.quoted(current)
    ctx.text(" on ")
    ctx.target()
    _decision_fields(ctx)


def _decision_delete(ctx: _Ctx) -> None:
    _resolve(ctx)
    current = _decision_title(ctx, ctx.get("decision_id"))
    ctx.strong("delete the decision")
    if current:
        ctx.text(" ")
        ctx.quoted(current)
    ctx.text(" from ")
    ctx.target()
    ctx.note("A decision it replaced becomes current again.")


def _decision_suggest(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("draft decisions")
    ctx.text(" for ")
    ctx.target()
    _version_suffix(ctx, "number")
    ctx.note("The drafts are suggestions; nothing is recorded until someone accepts them.")


def _access_request(ctx: _Ctx, request_id: Any) -> tuple[dict | None, dict | None, dict | None]:
    """``(request, artifact, requester)`` when the session may decide it —
    the decision route's own rule (the artifact's owner or an admin, a plain
    person account) — else Nones."""
    if not isinstance(request_id, str) or not request_id.strip() or not _user_id(ctx.user):
        return None, None, None
    try:
        from src.artifacts import access_requests
        from src.repositories import users_repo

        row = access_requests._repo().get(request_id.strip())
        if not row:
            return None, None, None
        artifact = access_requests._artifacts().get(row["artifact_id"])
        if artifact is None or not access_requests._may_decide(artifact, ctx.user):
            return None, None, None
        return row, artifact, users_repo().get_by_id(row["requester_user_id"])
    except Exception:
        logger.debug("action approval preview: access request lookup failed", exc_info=True)
        return None, None, None


_REQUEST_ROLES = {
    "reader": ("Reader", "They can open and read it; nobody else's access changes."),
    "commenter": ("Commenter", "They can read and comment on it; nobody else's access changes."),
    "editor": (
        "Editor",
        "They can publish new versions and change its settings; nobody else's access changes.",
    ),
}


def _quick_share_enabled() -> bool:
    try:
        from src.artifacts.access_requests import quick_share_enabled

        return quick_share_enabled()
    except Exception:
        logger.debug("action approval preview: quick share switch lookup failed", exc_info=True)
        return False


def _request_outcome(ctx: _Ctx, row: dict | None) -> None:
    if not row:
        return
    try:
        from src.artifacts.access_requests import data_outcomes

        outcome = data_outcomes([row], ctx.user).get(row["id"])
    except Exception:
        logger.debug("action approval preview: request outcome failed", exc_info=True)
        ctx.note("Whether they would get the live data could not be checked.")
        return
    if not outcome:
        return
    ctx.fact("Live data", _DATA_OUTCOME_WORDS.get(outcome["data"]))
    if not outcome["approvable"]:
        ctx.refuse("the artifact's live-data account may not serve this person")
    elif outcome["blockers"]:
        ctx.warn("The live data stays blocked for everyone because of " + _blocker_words(outcome["blockers"]) + ".")


def _access_request_decide(ctx: _Ctx) -> None:
    from app.chat import approval_preview as ap

    decision = ctx.get("decision")
    role_arg = ctx.get("role")
    role, role_note = _REQUEST_ROLES.get(role_arg if isinstance(role_arg, str) else "", _REQUEST_ROLES["reader"])
    row, artifact, requester = _access_request(ctx, ctx.get("request_id"))
    if artifact:
        ctx.artifact, ctx.readable = artifact, True
        ctx.artifact_title = str(artifact["title"]) if artifact.get("title") else None
        ctx.artifact_url = ap._reader_url(artifact)
    who = None
    if requester:
        name, email = requester.get("name"), requester.get("email")
        who = f"{name} ({email})" if name and email else (name or email)
    if decision == "approve":
        ctx.strong("give " + (str(who) if who else "the person who asked") + f" {role} access")
        ctx.text(" to ")
    elif decision == "decline":
        ctx.strong("decline " + (f"the request from {who}" if who else "a request"))
        ctx.text(" for access to ")
    else:
        ctx.strong("answer a request")
        ctx.text(" for access to ")
    ctx.target()
    if row:
        ctx.fact("Their message", _str(row.get("message")))
    if decision == "approve" and role != "Reader" and not _quick_share_enabled():
        ctx.refuse(f"Only Reader can be given when answering a request here, so {role} will be refused.")
    if decision != "approve" and isinstance(role_arg, str) and role_arg:
        ctx.fact("Role", f"{role}, not given: only an approval gives a role")
    if decision == "approve":
        _request_outcome(ctx, row)
        ctx.note(role_note)
    elif decision == "decline":
        ctx.note("They are told the request was declined, without your name.")


def _transfer_offer_row(ctx: _Ctx, transfer_id: Any, party: str) -> dict | None:
    if not isinstance(transfer_id, str) or not transfer_id.strip() or not _user_id(ctx.user):
        return None
    try:
        from src.artifacts import ownership_offers

        row = ownership_offers._transfers().get(transfer_id.strip())
        if not row or str(row[party]) != _user_id(ctx.user):
            return None
        return ownership_offers.present(row, ctx.user)
    except Exception:
        logger.debug("action approval preview: ownership offer lookup failed", exc_info=True)
        return None


def _person_label(person: dict | None) -> str | None:
    if not person:
        return None
    name, email = person.get("name"), person.get("email")
    label = f"{name} ({email})" if name and email else (name or email)
    return _str(label)


def _offer_target_label(value: Any) -> str | None:
    raw = _str(value)
    if not raw:
        return None
    try:
        from src.repositories import users_repo

        users = users_repo()
        person = users.get_by_email_ci(raw) if "@" in raw else users.get_by_id(raw)
        label = _person_label(person)
        return label or raw
    except Exception:
        return raw


def _transfer_offer(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("offer ownership")
    ctx.text(" of ")
    ctx.target()
    ctx.text(" to ")
    ctx.strong(_offer_target_label(ctx.get("to")) or "someone")
    ctx.fact("Message", _str(ctx.get("message")))
    ctx.note(
        "Nothing changes until they accept, and you can cancel until then. You stay an Editor. "
        "They are sent the title, your name and this message by email and chat."
    )


def _transfer_title(ctx: _Ctx, offer: dict | None) -> None:
    title = _str((offer or {}).get("artifact_title"))
    if title:
        ctx.quoted(title)
    else:
        ctx.text("an artifact")


def _transfer_accept(ctx: _Ctx) -> None:
    offer = _transfer_offer_row(ctx, ctx.get("transfer_id"), "to_user_id")
    ctx.strong("accept ownership")
    ctx.text(" of ")
    _transfer_title(ctx, offer)
    sender = _person_label((offer or {}).get("from_user"))
    if sender:
        ctx.text(" from ")
        ctx.strong(sender)
    ctx.fact("Their message", _str((offer or {}).get("message")))
    ctx.note("You become the owner of it as it is now. The previous owner becomes an Editor and is told.")


def _transfer_decline(ctx: _Ctx) -> None:
    offer = _transfer_offer_row(ctx, ctx.get("transfer_id"), "to_user_id")
    ctx.strong("decline ownership")
    ctx.text(" of ")
    _transfer_title(ctx, offer)
    sender = _person_label((offer or {}).get("from_user"))
    if sender:
        ctx.text(" from ")
        ctx.strong(sender)
    ctx.note("The owner is told and stays the owner.")


def _transfer_cancel(ctx: _Ctx) -> None:
    offer = _transfer_offer_row(ctx, ctx.get("transfer_id"), "from_user_id")
    ctx.strong("withdraw the offer")
    ctx.text(" of ")
    _transfer_title(ctx, offer)
    receiver = _person_label((offer or {}).get("to_user"))
    if receiver:
        ctx.text(" to ")
        ctx.strong(receiver)
    ctx.note("You stay the owner.")


def _code_review(ctx: _Ctx) -> None:
    _resolve(ctx)
    rerun = ctx.get("rerun") is True
    ctx.strong("check the live-data code again" if rerun else "read the live-data security check")
    ctx.text(" of ")
    ctx.target()
    _version_suffix(ctx, "version")


_EVENTS_LABEL = "Events"


def _events(ctx: _Ctx) -> None:
    events = _list(ctx.get("events"))
    ctx.fact(_EVENTS_LABEL, _names(events) if events else None)


def _watch_add(ctx: _Ctx) -> None:
    _resolve(ctx)
    channel = _str(ctx.get("channel"))
    ctx.strong("watch")
    ctx.text(" ")
    ctx.target()
    if channel:
        ctx.text(" through your channel ")
        ctx.quoted(channel)
    _events(ctx)


def _watched_channel(ctx: _Ctx) -> str | None:
    watch_id = ctx.get("watch_id")
    if not (ctx.artifact and isinstance(watch_id, str) and watch_id.strip()):
        return None
    try:
        from src.artifacts.service import service

        for w in service().list_watches(actor=_actor(ctx), artifact_id=str(ctx.artifact["id"])):
            if str(w.get("id")) == watch_id.strip():
                return _str(w.get("channel_name") or w.get("channel"))
    except Exception:
        logger.debug("action approval preview: watch lookup failed", exc_info=True)
    return None


def _watch_update(ctx: _Ctx) -> None:
    _resolve(ctx)
    channel = _watched_channel(ctx)
    ctx.strong("change what you watch")
    ctx.text(" on ")
    ctx.target()
    if channel:
        ctx.text(" through your channel ")
        ctx.quoted(channel)
    _events(ctx)


def _watch_remove(ctx: _Ctx) -> None:
    _resolve(ctx)
    channel = _watched_channel(ctx)
    ctx.strong("stop watching")
    ctx.text(" ")
    ctx.target()
    if channel:
        ctx.text(" through your channel ")
        ctx.quoted(channel)


def _personal_agent_settings_update(ctx: _Ctx) -> None:
    ctx.strong("change your Artifact updates settings")
    for label, key in (("Follow automatically", "auto_follow"), ("Paused", "paused")):
        value = ctx.get(key)
        if isinstance(value, bool):
            ctx.fact(label, "yes" if value else "no")
    for label, key in (("Digest time", "digest_local_time"), ("Time zone", "timezone")):
        value = _str(ctx.get(key))
        ctx.fact(label, "instance default" if value and value.lower() == "default" else value)


def _follow_add(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("follow")
    ctx.text(" ")
    ctx.target()


def _follow_remove(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("stop following")
    ctx.text(" ")
    ctx.target()


def _recent_remove(ctx: _Ctx) -> None:
    ctx.get("artifact_id")
    ctx.strong("remove one artifact from your Recently opened history")


def _recent_clear(ctx: _Ctx) -> None:
    ctx.strong("clear your whole Recently opened history")
    ctx.warn("This cannot be undone.")


def _recent_settings(ctx: _Ctx) -> None:
    days = ctx.get("retention_days")
    reset = ctx.get("reset")
    if reset is True:
        ctx.strong("keep your Recently opened history for the instance's limit")
    elif isinstance(days, int) and not isinstance(days, bool):
        ctx.strong("change how long your Recently opened history is kept")
        ctx.fact("Keep for", f"{days} days")
        ctx.note("Entries older than that are deleted at once.")
    else:
        ctx.strong("read how long your Recently opened history is kept")


def _rule_set(ctx: _Ctx) -> None:
    text = ctx.get("text")
    ctx.strong("propose this standing rule for your Artifact updates")
    if isinstance(text, str) and text.strip():
        ctx.body = _excerpt(text.strip(), "text", "The rule")
    else:
        ctx.refuse("it has no rule text")
    ctx.fact("Replaces rule", _str(ctx.get("replaces")))
    ctx.note("The rule takes effect only after you confirm it yourself with `agnes artifact updates rules confirm`.")


def _missed_report(ctx: _Ctx) -> None:
    ctx.strong("report a change your Artifact updates should have told you about")
    ctx.fact("Change", _str(ctx.get("event_id")))
    ctx.note("Your agent keeps a count of the changes you reported as missed.")


def _rule_remove(ctx: _Ctx) -> None:
    rule_id = ctx.get("rule_id")
    ctx.strong("propose removing a standing rule from your Artifact updates")
    current = None
    user_id = ctx.user.get("id") if isinstance(ctx.user, dict) else None
    if user_id and isinstance(rule_id, str) and rule_id.strip():
        try:
            from src.repositories import personal_agent_rules_repo

            found = personal_agent_rules_repo().get(str(user_id), rule_id.strip())
            current = found["text"] if found else None
        except Exception:
            logger.debug("action approval preview: rule lookup failed", exc_info=True)
    if current:
        ctx.body = _excerpt(str(current), "text", "The rule")
    else:
        ctx.fact("Rule", _str(rule_id))
    ctx.note(
        "The rule stays in force until you confirm the removal yourself with `agnes artifact updates rules confirm`."
    )


def _header_facts(ctx: _Ctx) -> None:
    name = _str(ctx.get("header_name"))
    has_value = ctx.get("header_value") is not None
    if ctx.get("clear_header") is True:
        ctx.fact("Auth header", "Removes the auth header")
    elif name or has_value:
        ctx.fact("Auth header", f"{name or 'set'} (value hidden)")


def _channel_fields(ctx: _Ctx) -> None:
    kind = ctx.get("target_kind")
    url, agent = _str(ctx.get("url")), _str(ctx.get("agent"))
    ctx.fact("Sends changes to the address", url)
    ctx.fact("Hands changes to the agent", agent)
    if kind is not None and kind not in ("url", "agent"):
        ctx.fact("Target", _raw(kind))
    ctx.fact("Instruction", _str(ctx.get("instruction")))
    deliver = ctx.get("deliver_to")
    if deliver is not None:
        from src.artifacts.watches import SURFACE_NAMES

        ctx.fact("Delivers to", _pick({**SURFACE_NAMES, "agnes": with_brand("{brand} notifications")}, deliver) or _raw(deliver))
    minutes = _int(ctx.get("digest_minutes"))
    if minutes is not None:
        ctx.fact("Collects changes for", f"{minutes} minute" + ("s" if minutes != 1 else "") + " before sending")
    active = ctx.get("active")
    if isinstance(active, bool):
        ctx.fact("Status", "Active" if active else "Paused")
    _header_facts(ctx)
    if url and kind != "agent":
        ctx.warn("Changes go to this outside address.")


def _channel_add(ctx: _Ctx) -> None:
    name = _str(ctx.get("name"))
    ctx.strong("create the watch channel")
    if name:
        ctx.text(" ")
        ctx.quoted(name)
    _channel_fields(ctx)


def _channel_update(ctx: _Ctx) -> None:
    channel = _str(ctx.get("channel"))
    ctx.strong("change your watch channel")
    if channel:
        ctx.text(" ")
        ctx.quoted(channel)
    ctx.fact("New name", _str(ctx.get("name")))
    _channel_fields(ctx)


def _channel_remove(ctx: _Ctx) -> None:
    channel = _str(ctx.get("channel"))
    ctx.strong("delete your watch channel")
    if channel:
        ctx.text(" ")
        ctx.quoted(channel)
    ctx.warn("Every watch that uses this channel stops too.")


def _channel_test(ctx: _Ctx) -> None:
    channel = _str(ctx.get("channel"))
    ctx.strong("send a test")
    ctx.text(" through your watch channel")
    if channel:
        ctx.text(" ")
        ctx.quoted(channel)


_WEBHOOK_EVENTS = {
    "read": "someone opens it",
    "version": "a new version is published",
    "comment": "a comment is added or changed",
    "expiry": "its expiry reminder is due",
    "engagement": "a measured visit ends",
    "certification": "a certified query it uses is certified again",
}
#: What a webhook sends when the call names no events (the tool's default).
_WEBHOOK_DEFAULT_EVENTS = ["read", "version", "comment"]


def _webhook_add(ctx: _Ctx) -> None:
    _resolve(ctx)
    url = _str(ctx.get("url"))
    host = _host(url)
    ctx.strong("send updates")
    ctx.text(" about ")
    ctx.target()
    ctx.text(f" to {host}" if host else " to another service")
    ctx.fact("Address", url)
    _header_facts(ctx)
    raw = ctx.get("events")
    events = _list(raw) if isinstance(raw, list) and _list(raw) else _WEBHOOK_DEFAULT_EVENTS
    ctx.fact("Sends an update when", _names([_WEBHOOK_EVENTS.get(e, e) for e in events]))
    ctx.warn(
        "Details of each of these events, including who opened it, go to this outside address."
        if "read" in events
        else "Details of each of these events go to this outside address."
    )


def _webhook_remove(ctx: _Ctx) -> None:
    _resolve(ctx)
    url = _webhook_url(ctx, ctx.get("webhook_id"))
    ctx.strong("stop sending updates")
    ctx.text(" about ")
    ctx.target()
    host = _host(url)
    ctx.text(f" to {host}" if host else " to one of its outside addresses")
    ctx.fact("Address", url)


def _webhook_test(ctx: _Ctx) -> None:
    _resolve(ctx)
    url = _webhook_url(ctx, ctx.get("webhook_id"))
    host = _host(url)
    ctx.strong("send a test update")
    ctx.text(" about ")
    ctx.target()
    ctx.text(f" to {host}" if host else " to one of its outside addresses")
    ctx.fact("Address", url)


def _webhook_test_url(ctx: _Ctx) -> None:
    _resolve(ctx)
    url = _str(ctx.get("url"))
    host = _host(url)
    ctx.strong("send a test update")
    ctx.text(" about ")
    ctx.target()
    ctx.text(f" to {host}" if host else " to an outside address")
    ctx.fact("Address", url)
    _header_facts(ctx)


def _excerpt(text: str, fmt: str, label: str) -> dict:
    cut = len(text) > CREATE_BODY_MAX_CHARS
    return {
        "text": text[:CREATE_BODY_MAX_CHARS] if cut else text,
        "format": fmt,
        "truncated": cut,
        "total_chars": len(text),
        "label": label,
    }


def _live_queries(ctx: _Ctx, queries: list) -> None:
    """Each submitted query with its SQL, bounded the way the version
    preview bounds them: the raw command is cut at 2 000 characters, so
    after a long document the card is the only place the SQL is visible."""
    from app.chat.approval_preview import LIVE_DATA_MAX_QUERIES, QUERY_SQL_MAX_CHARS

    shaped = [q for q in queries if isinstance(q, dict)]
    for q in shaped[:LIVE_DATA_MAX_QUERIES]:
        raw_sql = q.get("sql")
        sql = raw_sql if isinstance(raw_sql, str) else ""
        rows = _int(q.get("max_rows"))
        ctx.queries.append(
            {
                "name": str(q.get("name") or "unnamed query"),
                "sql": sql[:QUERY_SQL_MAX_CHARS],
                "sql_truncated": len(sql) > QUERY_SQL_MAX_CHARS,
                "description": _str(q.get("description")),
                "max_rows": rows,
            }
        )
    ctx.queries_omitted = max(0, len(shaped) - LIVE_DATA_MAX_QUERIES)


def _create(ctx: _Ctx) -> None:
    title = _str(ctx.get("title"))
    ctx.strong("publish a new artifact")
    if title:
        ctx.text(" ")
        ctx.quoted(title)
    visibility = ctx.get("visibility")
    if visibility is None:
        try:
            from app.instance_config import artifacts_config

            visibility = artifacts_config().get("default_visibility") or "instance"
        except Exception:
            logger.debug("action approval preview: artifacts config unavailable", exc_info=True)
            visibility = "instance"
    if visibility is not None:
        ctx.fact(
            "Who can open it",
            _pick(_VISIBILITY, visibility) or _raw(visibility),
        )
    starter = _str(ctx.get("starter"))
    ctx.fact("Starts from", f"the {starter} starter" if starter else None)
    design_system = _str(ctx.get("design_system"))
    ctx.fact("Design system", "none" if ctx.get("no_design_system") is True else design_system)
    ctx.fact("Document type", _str(ctx.get("content_system")))
    ctx.fact("Writing style", _str(ctx.get("writing_style")))
    queries = ctx.get("queries")
    if isinstance(queries, list) and queries:
        names = [str(q.get("name")) for q in queries if isinstance(q, dict) and q.get("name")]
        ctx.fact(
            "Live data",
            f"{len(queries)} quer" + ("y" if len(queries) == 1 else "ies") + (f" ({_names(names)})" if names else ""),
        )
        _live_queries(ctx, queries)
    from src.artifacts.queries import lock_choices_of

    _version_locks(ctx, lock_choices_of(queries))
    settings = ctx.get("data_settings")
    if isinstance(settings, str):
        try:
            settings = json.loads(settings)
        except ValueError:
            settings = None
    if isinstance(settings, dict) and settings:
        _data_settings_facts(ctx, settings.get, "Live data runs")
        for key in sorted(set(settings) - set(_DATA_SETTING_NAMES), key=str):
            ctx.fact(f"Not a live-data setting: {key}", _raw(settings[key]))
            ctx.refuse(f"{key} is not a live-data setting, so the create will be refused")
    declared = ctx.get("actions")
    if isinstance(declared, list) and declared:
        for position, action in enumerate(declared[:8], start=1):
            if not isinstance(action, dict):
                ctx.fact(f"Report action {position}", "not a valid declaration")
                continue
            task = str(action.get("task") or "")
            inputs = action.get("inputs") if isinstance(action.get("inputs"), dict) else {}
            mapping = ", ".join(f"{k}={v}" for k, v in inputs.items())
            ctx.fact(
                f"Report action: {action.get('label') or action.get('id')}",
                f"agent {action.get('agent_id')}"
                + (f"; inputs {mapping}" if mapping else "")
                + f"; task: {task[:400]}"
                + (" [truncated]" if len(task) > 400 else ""),
            )
    ctx.fact("Summary", _str(ctx.get("summary")))
    keywords = _list(ctx.get("keywords"))
    ctx.fact("Keywords", _names(keywords) if keywords else None)
    _properties_fact(ctx)
    html, markdown = ctx.get("html"), ctx.get("markdown")
    source = ctx.get("markdown_source")
    parts = ctx.get("parts")
    compiled: dict = {}
    if isinstance(parts, dict):
        compiled = _composed_facts(ctx, parts, title)
        source = compiled.get("markdown_source")
    if isinstance(markdown, str) and markdown:
        body, fmt = markdown, "markdown"
    elif isinstance(html, str) and html:
        body, fmt = html, "html"
    elif compiled.get("html"):
        body, fmt = compiled["html"], "html"
    else:
        body, fmt = None, None
    if body is not None and fmt is not None:
        ctx.body = _excerpt(body, fmt, "The document")
    if isinstance(markdown, str) and markdown and isinstance(html, str) and html:
        ctx.refuse("it sends the document both as HTML and as Markdown")
    elif body is None:
        ctx.refuse("it has no document to publish")
    if isinstance(source, str) and source:
        ctx.source = _excerpt(source, "text", "The Markdown export")
    if visibility == "public":
        ctx.warn("Anyone with the link will be able to open it, without signing in.")


def _composed_facts(ctx: _Ctx, parts: dict, title: str | None) -> dict:
    from app.chat import approval_preview as ap

    design = parts.get("design") if isinstance(parts.get("design"), dict) else {}
    ctx.fact("Composed from parts", "design, behaviour, content and data; the page below is compiled from them")
    ctx.fact("Design system", _str(design.get("system")))
    css = design.get("css")
    ctx.fact("Design CSS", _raw(css) if isinstance(css, str) and css else "none")
    behaviour = parts.get("behaviour")
    ctx.fact("Page script", _raw(behaviour) if isinstance(behaviour, str) and behaviour else "none")
    data = parts.get("data") if isinstance(parts.get("data"), dict) else {}
    if data:
        ctx.fact("Datasets", _names([str(name) for name in data]))
        ctx.warn("Every reader of the artifact can read its datasets, like its text.")
    compiled, refusals = ap._composed_payload(parts, title, None)
    for refusal in refusals:
        ctx.refuse(refusal)
    return compiled


def _admin_transfer(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("transfer")
    ctx.text(" ")
    ctx.target()
    ctx.strong(" to a new owner")
    ctx.fact("New owner", _user_label(ctx, ctx.get("new_owner_user_id")))


def _admin_reassign(ctx: _Ctx) -> None:
    source = _user_label(ctx, ctx.get("from_user_id"))
    target = _user_label(ctx, ctx.get("new_owner_user_id"))
    ids = ctx.get("artifact_ids")
    cursor = ctx.get("after")
    ctx.strong("reassign artifacts")
    ctx.text(" from ")
    ctx.text(source or "a person")
    ctx.text(" to ")
    ctx.text(target or "a new owner")
    ctx.fact("From", source)
    ctx.fact("New owner", target)
    if isinstance(ids, list) and ids:
        ctx.fact("Artifacts", f"{len(ids)} named artifact{'s' if len(ids) != 1 else ''}")
    else:
        ctx.fact("Artifacts", "The next batch of up to 100 that the person still owns")
    if isinstance(cursor, str) and cursor.strip():
        ctx.fact("Continues after", _bounded(cursor.strip()))
    ctx.warn(
        "Sharing is kept, but live-data settings, workflows, reminders and agent grants the previous owner set up "
        "may stop working or need setup again."
    )


def _admin_code_review(ctx: _Ctx) -> None:
    _resolve(ctx)
    decision = ctx.get("decision")
    if decision == "revoke":
        ctx.strong("revoke the approval")
        ctx.text(" of the live data of ")
    else:
        ctx.strong("approve the live data")
        ctx.text(" of ")
    ctx.target()
    if decision != "revoke":
        ctx.text(" despite its security check")
    _version_suffix(ctx, "version")
    ctx.fact("Reason", _str(ctx.get("reason")))


def _admin_audience(ctx: _Ctx) -> None:
    account = _str(ctx.get("service_account_id"))
    clear = ctx.get("clear") is True
    groups = ctx.get("group_ids")
    if clear:
        ctx.strong("clear the groups")
    elif isinstance(groups, list):
        ctx.strong("choose the groups")
    else:
        ctx.strong("read the groups")
    ctx.text(" a service account may show live artifact data to")
    ctx.fact("Service account", account)
    if isinstance(groups, list) and not clear:
        labels = [g for g in (_group_label(ctx, x) for x in groups) if g]
        ctx.fact("Groups", _names(labels) if labels else "None")


def _admin_public_link_off(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("turn off the public link")
    ctx.text(" of ")
    ctx.target()
    ctx.fact("Reason", _str(ctx.get("reason")))
    ctx.note("The old link stops working. Sharing with groups, people and guests stays, and the owner is notified.")


def _admin_previews_retry(ctx: _Ctx) -> None:
    ctx.strong("queue failed artifact previews again")
    ctx.fact("Reason", _str(ctx.get("reason")))
    ctx.note("At most 500 per run; nothing is deleted.")


def _admin_gc(ctx: _Ctx) -> None:
    ctx.strong("run the artifact clean-up now")
    ctx.note("It is the same sweep the server runs on its own schedule.")


def _content_examples(ctx: _Ctx) -> None:
    ctx.strong("install the example document types and writing styles")


def _design_examples(ctx: _Ctx) -> None:
    ctx.strong("install the starter design systems")


def _bundle_fact(ctx: _Ctx, label: str = "First version") -> None:
    """The bundle (a DTCG token document) shown as its JSON, bounded: it is
    what every artifact on this design system will render with."""
    bundle = ctx.get("bundle")
    if isinstance(bundle, dict):
        ctx.fact(label, "The bundle below")
        try:
            text = json.dumps(bundle, ensure_ascii=False, indent=2, default=str)
        except (TypeError, ValueError):
            text = str(bundle)
        ctx.body = _excerpt(text, "text", "The bundle")


def _design_create(ctx: _Ctx) -> None:
    name = _str(ctx.get("name"))
    ctx.strong("create the design system")
    if name:
        ctx.text(" ")
        ctx.quoted(name)
    ctx.fact("Short name", _str(ctx.get("slug")))
    ctx.fact("Description", _str(ctx.get("description")))
    _bundle_fact(ctx)


def _design_fork(ctx: _Ctx) -> None:
    ref = _str(ctx.get("ref"))
    name = _str(ctx.get("name"))
    ctx.strong("copy the design system")
    if ref:
        ctx.text(" ")
        ctx.quoted(ref)
    ctx.text(" into a new one")
    if name:
        ctx.text(" called ")
        ctx.quoted(name)
    ctx.fact("Short name", _str(ctx.get("slug")))
    ctx.fact("Description", _str(ctx.get("description")))


def _design_delete(ctx: _Ctx) -> None:
    ref = _str(ctx.get("ref"))
    n = _int(ctx.get("version"))
    ctx.strong(f"delete version {n} of the design system" if n is not None else "delete the design system")
    if ref:
        ctx.text(" ")
        ctx.quoted(ref)


def _design_version_add(ctx: _Ctx) -> None:
    ref = _str(ctx.get("ref"))
    ctx.strong("publish a new version of the design system")
    if ref:
        ctx.text(" ")
        ctx.quoted(ref)
    _bundle_fact(ctx, "Bundle")


#: tool → (headline, describer). The headline follows "Approval required · ".
def _domain_name(domain_id: str | None) -> str | None:
    if not domain_id:
        return None
    try:
        from src.repositories import memory_domains_repo

        domain = memory_domains_repo().get(domain_id)
    except Exception:  # noqa: BLE001
        return "a domain that could not be looked up"
    return str(domain["name"]) if domain else "a domain that does not exist"


def _reading_text(item: Any) -> str | None:
    if isinstance(item, str):
        return " ".join(item.split()) or None
    if not isinstance(item, dict):
        return None
    parts = [item.get("label"), item.get("statement")]
    text = ": ".join(" ".join(p.split()) for p in parts if isinstance(p, str) and p.strip())
    implies = item.get("implies")
    if isinstance(implies, str) and implies.strip():
        text = f"{text} (implies: {' '.join(implies.split())})" if text else " ".join(implies.split())
    return text or None


def _reading_labels(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [text for text in (_reading_text(item) for item in value) if text]


def _decision_request_file(ctx: _Ctx) -> None:
    ctx.strong("draft a request for a company decision")
    question = _str(ctx.get("question"))
    if question:
        ctx.text(": ")
        ctx.quoted(question)
    else:
        ctx.refuse("The request has no question.")
    ctx.fact("Context", _str(ctx.get("context")))
    ctx.fact("Domain", _domain_name(_str(ctx.get("domain_id"))) or "None chosen (admins route it)")
    readings = _reading_labels(ctx.get("readings"))
    for number, reading in enumerate(readings[:MAX_LISTED], start=1):
        ctx.fact(f"Competing answer {number}", _bounded(reading))
    if len(readings) > MAX_LISTED:
        ctx.fact("More competing answers", str(len(readings) - MAX_LISTED))
    ctx.note(
        "It is saved as a draft that only you see. It reaches the people who decide only after you confirm it "
        "on the Decision requests page or from your Inbox."
    )


def _workflow_update(ctx: _Ctx) -> None:
    from app.chat import workflow_update_preview as wup

    _resolve(ctx)
    base = _int(ctx.get("base_version"))
    definition = ctx.get("definition")
    yaml_text = ctx.get("yaml")
    explanation = _str(ctx.get("note"))
    ctx.strong("save a new version")
    ctx.text(" of ")
    ctx.target()
    if base is not None:
        ctx.text(f", based on version {base}")
    title = ctx.artifact_title if ctx.readable else None
    ctx.headline = (
        f"Save a new version of {title}" + (f", based on version {base}" if base is not None else "")
        if title
        else "Save a new version of a workflow"
    )
    try:
        outcome = wup.build(
            artifact=ctx.artifact,
            level=ctx.level,
            actor=_actor(ctx) if ctx.artifact else {},
            base_version=base,
            definition=definition,
            yaml_text=yaml_text,
        )
    except Exception:
        logger.debug("workflow update approval preview failed", exc_info=True)
        outcome = wup.UpdatePreview(warnings=[wup.UNREADABLE_SUMMARY])
    for text in outcome.notes:
        ctx.note(text)
    for text in outcome.warnings:
        ctx.warn(text)
    for text in outcome.refusals:
        ctx.refuse(text)
    if ctx.artifact is None:
        ctx.refuse("it names a workflow you cannot open")
    ctx.fact("Agent's explanation", explanation)
    for label, value in outcome.listed():
        ctx.fact(label, _bounded(value))
    if outcome.omitted:
        ctx.fact("More changes", _bounded(f"and {outcome.omitted} more not listed here: {outcome.omitted_summary}"))


def _page_target(ctx: _Ctx, action: str) -> None:
    _resolve(ctx)
    ctx.strong(action)
    ctx.text(" in ")
    ctx.target()
    page_id = ctx.get("page_id")
    from src.artifacts.pages import home_page_id

    is_home = page_id == "home" or (ctx.artifact is not None and page_id == home_page_id(str(ctx.artifact["id"])))
    ctx.fact("Page", "Homepage" if is_home else _str(page_id))


def _page_content(ctx: _Ctx) -> None:
    ctx.fact("Page title", _str(ctx.get("title")))
    markdown, html, source = ctx.get("markdown"), ctx.get("html"), ctx.get("markdown_source")
    if isinstance(html, str) and html.strip():
        ctx.body = _excerpt(html, "html", "The page content")
    if isinstance(source, str) and source.strip():
        ctx.fact("Markdown companion", source[:1000])
    if isinstance(markdown, str) and markdown.strip() and html is None and source is None:
        ctx.body = _excerpt(markdown, "markdown", "The page content")
    elif not (
        markdown is None and isinstance(html, str) and html.strip() and isinstance(source, str) and source.strip()
    ):
        ctx.refuse("supply Markdown or HTML with a meaningful Markdown companion")


def _properties_fact(ctx: _Ctx) -> None:
    properties = ctx.get("properties")
    if not isinstance(properties, dict):
        return
    text = json.dumps(properties, sort_keys=True, ensure_ascii=False, default=str)
    ctx.fact("Properties", text[:500] + (" [truncated]" if len(text) > 500 else "") if properties else "Cleared")


def _page_metadata(ctx: _Ctx) -> None:
    _properties_fact(ctx)
    ctx.fact("Summary", _str(ctx.get("summary")))
    keywords = ctx.get("keywords")
    if isinstance(keywords, list):
        ctx.fact("Keywords", _names(_list(keywords)) if _list(keywords) else "None")


def _page_create(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("create a page")
    ctx.text(" in ")
    ctx.target()
    _page_content(ctx)
    _page_metadata(ctx)
    ctx.note("The page shares its parent artifact's access permissions and has its own version history.")
    parent = ctx.get("parent_page_id")
    if parent is not None:
        ctx.fact("Parent page", "Top level" if parent == "home" else _str(parent))
    ctx.fact("Reserved page id", _str(ctx.get("page_id")))


def _page_publish(ctx: _Ctx) -> None:
    _page_target(ctx, "publish a new page version")
    _page_content(ctx)
    base = _int(ctx.get("base_version"))
    ctx.fact("Based on page version", str(base) if base is not None else None)
    ctx.fact("Version note", _str(ctx.get("note")))
    _page_metadata(ctx)
    ctx.note("A stale base version is refused so a newer page revision is not overwritten.")


def _section_replace(ctx: _Ctx) -> None:
    _page_target(ctx, "replace one section of a page")
    ctx.fact("Section", _str(ctx.get("section_id")))
    ctx.fact("New page title", _str(ctx.get("title")))
    read_hash = _str(ctx.get("expected_sha256"))
    ctx.fact("Section as read", read_hash[:12] if read_hash else None)
    ctx.get("idempotency_key")
    markdown = ctx.get("markdown")
    if isinstance(markdown, str) and markdown.strip():
        ctx.body = _excerpt(markdown, "markdown", "The new section text")
    else:
        ctx.refuse("supply the new section text")
    base = _int(ctx.get("base_version"))
    ctx.fact("Based on page version", str(base) if base is not None else None)
    ctx.fact("Version note", _str(ctx.get("note")))
    _page_metadata(ctx)
    ctx.note("Everything outside the section is kept as it is. A section that changed since it was read is refused.")


def _sheet_create(ctx: _Ctx) -> None:
    title = _str(ctx.get("title"))
    ctx.strong("create a Sheet")
    if title:
        ctx.text(" ")
        ctx.quoted(title)
    ctx.fact("Starts from", "an uploaded xlsx workbook" if ctx.get("xlsx_base64") else "an empty workbook")
    ctx.note("The new Sheet is private: only its creator can open it until it is shared.")


def _sheet_write(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("write cells in the Sheet")
    ctx.text(" ")
    ctx.target()
    cells = ctx.get("cells")
    if isinstance(cells, list) and cells:
        ctx.fact("Cells", str(len(cells)))
        for position, item in enumerate(cells[:5], start=1):
            if isinstance(item, dict):
                sheet = item.get("sheet")
                where = f"{sheet}!" if isinstance(sheet, str) and sheet else ""
                ctx.fact(f"Cell {position}", _raw(f"{where}{item.get('cell')} = {item.get('input')}"))
    else:
        ctx.refuse("supply the cells to write")
    base = _int(ctx.get("base_revision"))
    ctx.fact("Based on revision", str(base) if base is not None else "the current one")
    generation = _int(ctx.get("generation"))
    ctx.fact("Draft generation", str(generation) if generation is not None else None)
    ctx.fact("Retry key", _str(ctx.get("idempotency_key")))
    ctx.note("Every editor of the Sheet sees the change at once; readers only after it is published.")


def _sheet_publish(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("publish a new version of the Sheet")
    ctx.text(" ")
    ctx.target()
    revision = _int(ctx.get("revision"))
    ctx.fact("Draft revision", str(revision) if revision is not None else "the current one")
    generation = _int(ctx.get("generation"))
    ctx.fact("Draft generation", str(generation) if generation is not None else None)
    ctx.note("Everyone who can open the Sheet sees the new version, unless another version is pinned.")


def _convert_media(ctx: _Ctx) -> None:
    _page_target(ctx, "move the inline media of a page into stored assets")
    ctx.get("idempotency_key")
    base = _int(ctx.get("base_version"))
    ctx.fact("Based on page version", str(base) if base is not None else None)
    ctx.fact("Version note", _str(ctx.get("note")))
    ctx.note(
        "Inline images and media are stored as assets and the page is published as one new revision. "
        "Earlier revisions keep their inline media, so storage grows first. A stale base version is refused."
    )


_PART_OPS = {
    "set_text": lambda item: f"text of block {_raw(item.get('block_id'))} -> {_raw(item.get('text'))}",
    "insert_block": lambda item: (
        "new block "
        + (f"after {_raw(item.get('after'))}" if item.get("after") else f"before {_raw(item.get('before'))}")
        + f": {_raw(item.get('html'))}"
    ),
    "delete_block": lambda item: f"remove block {_raw(item.get('block_id'))}",
    "set_block": lambda item: f"block {_raw(item.get('block_id'))} -> {_raw(item.get('html'))}",
    "set_data": lambda item: (
        f"dataset {_raw(item.get('dataset'))} at {_raw(item.get('json_pointer'))} -> "
        f"{_raw(json.dumps(item.get('value'), ensure_ascii=False))}"
    ),
    "put_data": lambda item: (
        f"dataset {_raw(item.get('dataset'))} "
        + ("removed" if item.get("json") is None else f"replaced ({len(json.dumps(item.get('json')))} characters)")
    ),
    "patch_part": lambda item: f"{_raw(item.get('part'))} part: {_raw(item.get('old'))} -> {_raw(item.get('new'))}",
}


def _meta_facts(ctx: _Ctx, position: int, item: dict) -> None:
    fields = [name for name in ("keywords", "title", "summary") if name in item]
    ctx.fact(f"Change {position}", "set " + ", ".join(fields) if fields else "no title, summary or keywords given")
    if "keywords" in item:
        keywords = item.get("keywords")
        if keywords in ("", []):
            ctx.fact("Remove keywords", "yes")
        elif isinstance(keywords, list):
            ctx.fact("New keywords", _raw(", ".join(str(word) for word in keywords)))
        else:
            ctx.fact("New keywords", _raw(keywords))
    if "title" in item:
        ctx.fact("New title", _raw(item.get("title")))
    if "summary" in item:
        summary = item.get("summary")
        if summary == "":
            ctx.fact("Remove summary", "yes")
        else:
            ctx.fact("New summary", _raw(summary))


def _artifact_render(ctx: _Ctx) -> None:
    url = _str(ctx.get("url"))
    if ctx.has("artifact_id"):
        _resolve(ctx)
        ctx.strong("open in a headless browser")
        ctx.text(" ")
        ctx.target()
        version = _int(ctx.get("version"))
        ctx.fact("Version", str(version) if version is not None else "newest")
        if url:
            ctx.refuse("give an artifact or a web address, not both")
    else:
        ctx.strong("open a web address in a headless browser")
        if url:
            ctx.text(" ")
            ctx.quoted(url)
        else:
            ctx.refuse("give an artifact or a web address")
        version = _int(ctx.get("version"))
        if version is not None:
            ctx.fact("Version", str(version))
            ctx.refuse("a version needs an artifact, not a web address")
    viewports = ctx.get("viewports")
    shapes = [str(v) for v in viewports if isinstance(v, str)] if isinstance(viewports, list) else []
    ctx.fact("Screen sizes", ", ".join(shapes[:3]) if shapes else "desktop, phone")
    wait = _int(ctx.get("wait_ms"))
    ctx.fact("Longest wait", f"{wait} ms" if wait is not None else None)
    ctx.fact("Colour scheme", _str(ctx.get("color_scheme")))
    ctx.fact("Whole page", "yes" if ctx.get("full_page") is True else None)
    traced = ctx.get("trace") is True
    ctx.fact("Check bound numbers", "yes, each one is read again from its data" if traced else None)
    selector = _str(ctx.get("selector"))
    ctx.fact("Only numbers inside", selector)
    if selector and not traced:
        ctx.refuse("a part of the page to check needs the number check")
    ctx.note(
        with_brand(
            "{brand} loads the page in a browser on the server and returns screenshots and load errors to this "
            "conversation. An artifact opens with your read access; a web address opens without any {brand} sign-in, "
            "only where agent sandboxes may connect."
        )
    )


def _artifact_edit(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("change the page")
    ctx.text(" of ")
    ctx.target()
    ops = ctx.get("ops")
    items = [item for item in ops if isinstance(item, dict)] if isinstance(ops, list) else []
    take = ctx.get("take")
    taken = take if isinstance(take, dict) and take else None
    look_changes = False
    if items:
        ctx.fact("Changes", str(len(items)))
        for position, item in enumerate(items, start=1):
            kind = item.get("op")
            if kind == "set_meta":
                _meta_facts(ctx, position, item)
                if ctx.get("to") == "working_copy":
                    ctx.refuse("title, summary and keywords change a published version, not a working copy")
                continue
            if kind in _PART_OPS:
                ctx.fact(f"Change {position}", _raw(_PART_OPS[kind](item)))
                look_changes = look_changes or kind == "patch_part"
                continue
            if kind != "replace_text":
                ctx.fact(f"Change {position}", _raw(f"unsupported operation {_raw(kind)}"))
                continue
            target = item.get("old") if item.get("old") is not None else f"text span {_raw(item.get('span'))}"
            ctx.fact(f"Change {position}", _raw(f"{_raw(target)} -> {_raw(item.get('new'))}"))
    elif not taken:
        ctx.refuse("supply the changes to make")
    if taken:
        for role, number in sorted(taken.items()):
            ctx.fact(f"Takes the {_raw(role)} part from", _taken_label(ctx, role, number))
    ctx.get("idempotency_key")
    base = _int(ctx.get("base_version"))
    ctx.fact("Based on version", str(base) if base is not None else None)
    source = _int(ctx.get("from_version"))
    ctx.fact("Edits the page of version", str(source) if source is not None else None)
    ctx.fact("Version note", _str(ctx.get("note")))
    if ctx.get("to") == "working_copy":
        ctx.fact("Goes to", "your private working copy; readers keep seeing the published version")
    if look_changes or taken:
        ctx.warn("This changes the design or behaviour of the page; a locked look refuses it.")
    ctx.note(
        "On a single HTML page only the matched text changes; on a composed page only the named parts change, "
        "and the receipt lists their hashes. How the page looks is not checked. A stale base version is refused."
    )


def _taken_label(ctx: _Ctx, role: Any, number: Any) -> str:
    label = f"version {_raw(number)}"
    if not ctx.artifact or not isinstance(number, int) or isinstance(number, bool):
        return label
    try:
        from src.artifacts.composed_publish import optional_repo

        repo = optional_repo()
        rows = repo.version_parts(str(ctx.artifact["id"]), number) if repo is not None else []
    except Exception:
        logger.debug("action approval preview: parts of the taken version unavailable", exc_info=True)
        return label
    sha = next((row["sha256"] for row in rows if row["role"] == role), None)
    return f"{label} (sha256 {sha})" if sha else f"{label}, which is not a composed version"


def _artifact_lock(ctx: _Ctx) -> None:
    _resolve(ctx)
    locked = ctx.get("locked")
    ctx.strong("lock the look" if locked is True else "unlock the look")
    ctx.text(" of ")
    ctx.target()
    if not isinstance(locked, bool):
        ctx.refuse("say whether to lock or unlock")
    ctx.note(
        "Locked, every publish that changes the design or behaviour part is refused until the owner unlocks; "
        "text and data edits keep working. Only the owner can do this."
    )


def _working_copy_publish(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("publish your unpublished changes")
    ctx.text(" to ")
    ctx.target()
    revision = _int(ctx.get("expected_revision"))
    ctx.fact("Working copy revision", str(revision) if revision is not None else None)
    ctx.fact("Working copy", _str(ctx.get("working_copy_id")))
    ctx.fact("Version note", _str(ctx.get("note")))
    if ctx.get("overwrite") is True:
        ctx.warn("A newer version was published meanwhile; this replaces what it shows with your copy.")
    if ctx.artifact and ctx.artifact.get("head_mode") == "pinned":
        ctx.note(
            "Readers keep seeing the pinned version until it is changed; your copy is saved as a new version and deleted."
        )
    else:
        ctx.note("Readers see the new version right away, and the working copy is deleted.")


def _working_copy_discard(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("discard your unpublished changes")
    ctx.text(" to ")
    ctx.target()
    ctx.note("The working copy and its earlier revisions are deleted. Readers keep seeing the published version.")


def _working_copy_restore(ctx: _Ctx) -> None:
    _resolve(ctx)
    revision = _int(ctx.get("revision"))
    expected = _int(ctx.get("expected_revision"))
    only = _int(ctx.get("only"))
    partial = only is not None and only != expected
    single = partial and revision is not None and only is not None and only - revision == 1
    if single:
        ctx.strong("undo one change in your working copy")
    elif partial:
        ctx.strong("undo some changes in your working copy")
    else:
        ctx.strong("return your working copy")
    ctx.text(" of ")
    ctx.target()
    if partial:
        if single:
            ctx.fact("Undo the change that made revision", str(only))
        else:
            ctx.fact(
                "Undo the changes that made revisions",
                f"{revision + 1} to {only}" if revision is not None else str(only),
            )
        ctx.fact("Later changes", "Kept, unless they edit the same text")
    else:
        ctx.fact("Back to revision", str(revision) if revision is not None else None)
        ctx.fact("Undo only the change that made revision", str(only) if only is not None else None)
    ctx.fact("Current revision", str(expected) if expected is not None else None)
    ctx.fact("Working copy", _str(ctx.get("working_copy_id")))
    ctx.note("Nothing is published. Readers keep seeing the published version.")


def _page_trash(ctx: _Ctx) -> None:
    _page_target(ctx, "move a page to the trash")
    ctx.note(
        "The page can be restored with the same identity and version history. The homepage cannot be removed here."
    )


def _page_move(ctx: _Ctx) -> None:
    _page_target(ctx, "move a page")
    parent = ctx.get("parent_page_id")
    ctx.fact("New parent page", "Top level" if parent in (None, "home") else _str(parent))
    position = ctx.get("position")
    if isinstance(position, int) and not isinstance(position, bool):
        ctx.fact("Position among siblings", str(position))
    ctx.note("Only the page's place in the tree changes; its identity, content and version history stay.")


def _page_restore(ctx: _Ctx) -> None:
    _page_target(ctx, "restore a page")
    ctx.note("The page returns with its existing identity and version history.")


def _asset_delete(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("delete an unused asset")
    ctx.text(" of ")
    ctx.target()
    ctx.fact("Asset", _str(ctx.get("sha256")))
    ctx.note("An asset no page uses is deleted after the grace period; one a page uses is refused.")


def _space_set(ctx: _Ctx) -> None:
    _resolve(ctx)
    enabled = ctx.get("enabled")
    if enabled is None:
        enabled = True
    ctx.strong("enable Space status" if enabled is True else "disable Space status")
    ctx.text(" for ")
    ctx.target()
    ctx.fact("Space", _on_off(enabled) or _raw(enabled))
    ctx.note("The homepage keeps its content and sharing. Disabling requires an empty Space.")


def _space_curate(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("curate the Space")
    ctx.text(" ")
    ctx.target()
    ctx.fact("Home Page mode", _str(ctx.get("home_mode")))
    ctx.fact("Index layout", _str(ctx.get("index_layout")))
    if ctx.get("navigation_enabled") is not None:
        ctx.fact("Navigation header", "enabled" if ctx.get("navigation_enabled") else "disabled")
    if ctx.get("map_initially_open") is not None:
        ctx.fact("Space map on arrival", "open" if ctx.get("map_initially_open") else "closed")
    ctx.fact("Base revision", _raw(ctx.get("base_revision")))
    ctx.fact("Base incarnation", _str(ctx.get("base_incarnation")))
    members = ctx.get("members")
    if isinstance(members, list):
        labels = [
            f"{_other_artifact_label(ctx, row.get('id'))} ({row.get('group_label') or 'ungrouped'})"
            for row in members[:20]
            if isinstance(row, dict)
        ]
        ctx.fact("Ordered members", "; ".join(labels) if labels else "Empty Space")
        if len(members) > 20:
            ctx.note("Only the first 20 submitted members are shown; inspect Technical details for the complete order.")
    ctx.note(
        "Replaces the complete order and groups atomically. Independent sharing and authored document history stay unchanged."
    )


def _space_member_add(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("add or reposition an artifact")
    ctx.text(" in the Space ")
    ctx.target()
    ctx.fact("Member artifact", _other_artifact_label(ctx, ctx.get("member_id")))
    position = _int(ctx.get("position"))
    ctx.fact(
        "Position",
        str(position) if position is not None else "Append a new member; preserve an existing member's position",
    )
    label = ctx.get("group_label")
    ctx.fact("Group", str(label) if isinstance(label, str) and label.strip() else "Keep the current group")
    ctx.note("Membership does not grant access to the member artifact. Its sharing stays independent.")


def _space_member_remove(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("remove a member")
    ctx.text(" from the Space ")
    ctx.target()
    ctx.fact("Member artifact", _other_artifact_label(ctx, ctx.get("member_id")))
    ctx.note("Only membership is removed. The member artifact and its sharing remain unchanged.")


def _agent_content_grant(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("allow an agent to edit content")
    ctx.text(" in ")
    ctx.target()
    ctx.fact("Agent ID", _str(ctx.get("agent_id")))
    ctx.note("Only the human artifact owner can grant this. The agent still needs ordinary read access.")
    ctx.note("This permits content edits, not sharing, settings or granting access to others.")


def _agent_content_revoke(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("revoke an agent's content editing grant")
    ctx.text(" for ")
    ctx.target()
    ctx.fact("Agent ID", _str(ctx.get("agent_id")))
    ctx.note("Only the human artifact owner can revoke this grant. Ordinary read access is unchanged.")


ACTIONS: dict[str, tuple[str, Callable[[_Ctx], None]]] = {
    "decision_request_file": ("Draft a decision request", _decision_request_file),
    "workflow_update": ("Save a new workflow version", _workflow_update),
    "artifact_page_create": ("Create an artifact page", _page_create),
    "artifact_page_publish": ("Publish a page version", _page_publish),
    "artifact_page_section_replace": ("Replace a page section", _section_replace),
    "artifact_page_convert_media": ("Convert inline media of a page", _convert_media),
    "artifact_edit": ("Change an HTML artifact", _artifact_edit),
    "artifact_working_copy_publish": ("Publish your unpublished changes", _working_copy_publish),
    "artifact_working_copy_discard": ("Discard your unpublished changes", _working_copy_discard),
    "artifact_working_copy_restore": ("Return your working copy to a revision", _working_copy_restore),
    "artifact_lock": ("Lock or unlock the look of an artifact", _artifact_lock),
    "artifact_render": ("Render a page in a browser", _artifact_render),
    "artifact_sheet_create": ("Create a Sheet", _sheet_create),
    "artifact_sheet_write": ("Write cells in a Sheet", _sheet_write),
    "artifact_sheet_publish": ("Publish a Sheet version", _sheet_publish),
    "artifact_page_trash": ("Move a page to the trash", _page_trash),
    "artifact_page_restore": ("Restore a page", _page_restore),
    "artifact_page_move": ("Move a page in the tree", _page_move),
    "artifact_asset_delete": ("Delete an unused asset", _asset_delete),
    "artifact_space_curate": ("Curate a Space", _space_curate),
    "artifact_space_set": ("Change Space status", _space_set),
    "artifact_space_member_add": ("Add or reposition a Space member", _space_member_add),
    "artifact_space_member_remove": ("Remove a Space member", _space_member_remove),
    "artifact_agent_content_grant": ("Grant agent content editing", _agent_content_grant),
    "artifact_agent_content_revoke": ("Revoke agent content editing", _agent_content_revoke),
    "artifact_share": ("Share an artifact", _share),
    "artifact_unshare": ("Stop sharing an artifact", _unshare),
    "artifact_password": ("Set a link password", _password),
    "artifact_rotate_link": ("Replace the share link", _rotate_link),
    "artifact_trash": ("Move an artifact to the trash", _trash),
    "artifact_review_trash": ("Move artifacts to the trash", _review_trash),
    "artifact_restore": ("Restore an artifact", _restore),
    "artifact_purge": ("Permanently delete an artifact", _purge),
    "artifact_version_delete": ("Delete a version", _version_delete),
    "artifact_pin_head": ("Choose the version readers see", _pin_head),
    "artifact_settings": ("Change artifact settings", _settings),
    "artifact_data_settings": ("Change live-data settings", _data_settings),
    "artifact_refresh": ("Refresh live data", _refresh),
    "artifact_set_cover": ("Set a cover image", _set_cover),
    "artifact_clear_cover": ("Remove the cover image", _clear_cover),
    "artifact_set_summary": ("Set the summary and keywords", _set_summary),
    "artifact_suggest_summary": ("Draft a summary", _suggest_summary),
    "artifact_tag": ("Change your tags", _tag),
    "artifact_link_add": ("Link a related artifact", _link_add),
    "artifact_link_remove": ("Unlink a related artifact", _link_remove),
    "artifact_comment_delete": ("Delete a comment", _comment_delete),
    "artifact_comment_status": ("Update a comment", _comment_status),
    "artifact_decision_add": ("Record a decision", _decision_add),
    "artifact_decision_update": ("Edit a decision", _decision_update),
    "artifact_decision_delete": ("Delete a decision", _decision_delete),
    "artifact_decision_suggest": ("Draft decisions", _decision_suggest),
    "artifact_access_request_decide": ("Answer a request for access", _access_request_decide),
    "artifact_transfer_offer": ("Offer an artifact to another person", _transfer_offer),
    "artifact_transfer_accept": ("Accept an artifact offered to you", _transfer_accept),
    "artifact_transfer_decline": ("Decline an artifact offered to you", _transfer_decline),
    "artifact_transfer_cancel": ("Withdraw an ownership offer", _transfer_cancel),
    "artifact_code_review": ("Check live-data code for risks", _code_review),
    "artifact_follow_add": ("Follow an artifact", _follow_add),
    "personal_agent_settings_update": ("Change your Artifact updates settings", _personal_agent_settings_update),
    "artifact_follow_remove": ("Stop following an artifact", _follow_remove),
    "artifact_recent_remove": ("Remove from Recently opened", _recent_remove),
    "artifact_recent_clear": ("Clear Recently opened", _recent_clear),
    "artifact_recent_settings": ("Change how long Recently opened is kept", _recent_settings),
    "personal_agent_rule_set": ("Propose a rule for your Artifact updates", _rule_set),
    "personal_agent_rule_remove": ("Propose removing a rule from your Artifact updates", _rule_remove),
    "personal_agent_report_missed": ("Report a missed change to your Artifact updates", _missed_report),
    "artifact_watch_add": ("Watch an artifact", _watch_add),
    "artifact_watch_update": ("Change what you watch on an artifact", _watch_update),
    "artifact_watch_remove": ("Stop watching an artifact", _watch_remove),
    "artifact_watch_channel_add": ("Create a watch channel", _channel_add),
    "artifact_watch_channel_update": ("Change a watch channel", _channel_update),
    "artifact_watch_channel_remove": ("Delete a watch channel", _channel_remove),
    "artifact_watch_channel_test": ("Test a watch channel", _channel_test),
    "artifact_webhook_add": ("Send updates to another service", _webhook_add),
    "artifact_webhook_remove": ("Stop sending updates to a service", _webhook_remove),
    "artifact_webhook_test": ("Send a test update", _webhook_test),
    "artifact_webhook_test_url": ("Send a test update", _webhook_test_url),
    "artifact_create": ("Publish a new artifact", _create),
    "admin_artifacts_transfer": ("Transfer an artifact", _admin_transfer),
    "admin_artifacts_reassign": ("Reassign a person's artifacts", _admin_reassign),
    "admin_artifacts_code_review": ("Approve live data that failed its check", _admin_code_review),
    "admin_artifacts_audience": ("Choose who a service account shows data to", _admin_audience),
    "admin_artifacts_gc": ("Clean up artifacts", _admin_gc),
    "admin_artifacts_public_link_off": ("Turn off an artifact's public link", _admin_public_link_off),
    "admin_artifacts_previews_retry": ("Retry failed artifact previews", _admin_previews_retry),
    "content_system_import_examples": ("Install example document types", _content_examples),
    "design_system_import_examples": ("Install starter design systems", _design_examples),
    "design_system_create": ("Create a design system", _design_create),
    "design_system_fork": ("Copy a design system", _design_fork),
    "design_system_delete": ("Delete a design system", _design_delete),
    "design_system_version_add": ("Publish a design system version", _design_version_add),
}

#: Tools whose arguments can carry a secret, mapped to the ONLY arguments
#: that are safe to show. An allowlist, not a list of secret names: a
#: password the model puts in an unexpected or nested field is blanked too.
#: Everything else is never on the card and is blanked in the visible
#: ``command`` before the frame fans out (web card, replay, Slack).
SECRET_TOOLS_SAFE_ARGUMENTS: dict[str, frozenset[str]] = {
    "artifact_password": frozenset({"artifact_id", "clear"}),
    "artifact_webhook_add": frozenset({"artifact_id", "url", "events", "header_name"}),
    "artifact_webhook_test_url": frozenset({"artifact_id", "url", "header_name"}),
    "artifact_watch_channel_add": frozenset(
        {"name", "target_kind", "url", "agent", "instruction", "deliver_to", "digest_minutes", "header_name"}
    ),
    "artifact_watch_channel_update": frozenset(
        {"channel", "name", "instruction", "deliver_to", "digest_minutes", "active", "header_name", "clear_header"}
    ),
}


def build_action_preview(name: str, arguments: dict | None, user: Any) -> dict | None:
    """The ``action`` preview for bare tool ``name``, or ``None`` when it is
    not one of :data:`ACTIONS`."""
    entry = ACTIONS.get(name)
    if entry is None:
        return None
    headline, describe = entry
    args = arguments if isinstance(arguments, dict) else {}
    ctx = _Ctx(name, args, user)
    describe(ctx)
    ctx.text(".")
    if ctx.headline:
        headline = ctx.headline
    safe = SECRET_TOOLS_SAFE_ARGUMENTS.get(name)
    extra = [
        {"label": f"Also sets {key}", "value": _raw(args[key]) if safe is None or key in safe else MASKED}
        for key in sorted(args)
        if key not in ctx.used and args[key] is not None
    ]
    return {
        "kind": "action",
        "tool": name,
        "headline": headline,
        "readable": ctx.readable,
        "artifact_title": ctx.artifact_title,
        "artifact_url": ctx.artifact_url,
        "sentence": ctx.parts,
        "facts": ctx.facts + extra,
        "warnings": ctx.warnings,
        "refusals": ctx.refusals,
        "notes": ctx.notes,
        "body": ctx.body["text"] if ctx.body else None,
        "body_format": ctx.body["format"] if ctx.body else None,
        "body_truncated": bool(ctx.body and ctx.body["truncated"]),
        "body_total_chars": ctx.body["total_chars"] if ctx.body else None,
        "body_label": ctx.body["label"] if ctx.body else None,
        "markdown_source": ctx.source["text"] if ctx.source else None,
        "markdown_source_truncated": bool(ctx.source and ctx.source["truncated"]),
        "markdown_source_total_chars": ctx.source["total_chars"] if ctx.source else None,
        "queries": ctx.queries,
        "queries_omitted": ctx.queries_omitted,
    }


def _masked_args(args: dict, safe: frozenset[str]) -> dict:
    """A COPY of ``args`` with every value outside ``safe`` blanked, nested
    or not — never mutated in place: a provider may still hold the same
    dict."""
    return {k: (v if k in safe or v is None else MASKED) for k, v in args.items()}


#: The native runner's MCP approval command: ``<tool>(<json arguments>)``.
#: A command cut at the providers' 2 000-character bound has no closing
#: parenthesis; it still keeps its tool name.
_CALL_SHAPE = re.compile(r"\A(?P<name>[\w.\-]+)\((?P<args>.*?)\)?\Z", re.DOTALL)


def _masked_command(command: str, safe: frozenset[str]) -> str:
    """The visible ``command`` with each secret blanked. The shape that reaches
    here is the native runner's ``name(<json>)`` (or a bare JSON object).
    Anything that cannot be parsed keeps only the tool name — better a thin
    disclosure than a password on screen."""
    match = _CALL_SHAPE.match(command.strip())
    prefix, body = (match.group("name"), match.group("args")) if match else (None, command)
    try:
        parsed = json.loads(body)
    except ValueError:
        parsed = None
    if not isinstance(parsed, dict):
        return f"{prefix}(arguments hidden: they include a secret)" if prefix else ""
    text = json.dumps(_masked_args(parsed, safe), ensure_ascii=False, indent=None if prefix else 2)
    return f"{prefix}({text})" if prefix else text


def mask_secret_arguments(frame: dict, name: str | None) -> None:
    """Blank a secret argument (a link password) wherever a frame carries
    the call's arguments: an ``approval_request``'s visible ``command`` and
    raw ``arguments``, a ``tool_call``'s ``args``. Run on every frame before
    the fan-out, so the web card, the tool row, the pending-approval replay,
    the persisted message parts, AG-UI and the Slack nudge never see it."""
    safe = SECRET_TOOLS_SAFE_ARGUMENTS.get(name or "")
    if safe is None:
        return
    command = frame.get("command")
    if isinstance(command, str) and command.strip():
        frame["command"] = _masked_command(command, safe)
    for key in ("args", "arguments"):
        value = frame.get(key)
        if isinstance(value, dict):
            frame[key] = _masked_args(value, safe)
        elif isinstance(value, str) and value.strip():
            frame[key] = _masked_command(value, safe)


__all__ = [
    "ACTIONS",
    "ACTION_APPROVAL_REASON",
    "FACT_VALUE_MAX_CHARS",
    "MASKED",
    "SECRET_TOOLS_SAFE_ARGUMENTS",
    "build_action_preview",
    "mask_secret_arguments",
]
