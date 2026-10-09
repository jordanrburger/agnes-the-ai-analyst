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

import json
import logging
from collections.abc import Callable
from typing import Any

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
_DELIVER_TO = {"agnes": "Agnes notifications", "telegram": "Telegram", "slack": "Slack"}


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
        self.notes: list[str] = []
        self.body: dict | None = None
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
        self.warnings.append(text)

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


def _user_id(user: Any) -> str | None:
    if isinstance(user, dict):
        value = user.get("id")
        return str(value) if value else None
    return None


def _group_label(ctx: _Ctx, ref: Any) -> str | None:
    """A group id or name as the person knows it: its name when it is one
    of the audiences they may share into (the Share dialog's own list),
    otherwise the reference as given. Only a plain user row is looked up —
    a co-session or scoped agent sees the reference."""
    if not isinstance(ref, str) or not ref.strip():
        return None
    ref = ref.strip()
    uid = _user_id(ctx.user)
    if uid:
        try:
            from app.auth.access import is_user_admin
            from app.services.library_sharing import share_targets

            for t in share_targets(uid, is_admin=is_user_admin(uid)):
                if t.id == ref or (t.name or "").lower() == ref.lower():
                    return _bounded(t.name or ref)
        except Exception:
            logger.debug("action approval preview: group lookup failed", exc_info=True)
    return _bounded(ref)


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
    return f"user {_bounded(user_id.strip())}"


def _version_suffix(ctx: _Ctx, name: str) -> None:
    n = _int(ctx.get(name))
    if n is not None:
        ctx.text(f" (version {n})")


# ── per-tool descriptions ───────────────────────────────────────────────────
#
# Each describer fills the sentence (after "<brand> wants to ") and the facts.
# It must READ every argument it renders through ``ctx.get`` so the generic
# "Also sets" fallback skips exactly those.


def _share(ctx: _Ctx) -> None:
    _resolve(ctx)
    group = _group_label(ctx, ctx.get("group_id"))
    people = _list(ctx.get("users"))
    level = ctx.get("level")
    role = "Reader" if level is None else _pick(_ROLE, level)
    ctx.strong("share")
    ctx.text(" ")
    ctx.target()
    who = []
    if group:
        who.append("Everyone" if group.lower() == "everyone" else group)
    if people:
        who.append(people[0] if len(people) == 1 else f"{len(people)} people")
    if who:
        ctx.text(" with " + " and ".join(who))
    if role:
        ctx.text(f" as {role}")
    ctx.fact("Group", group)
    ctx.fact("People", _names(people) if people else None)
    ctx.fact("Role", _pick(_ROLE_MEANING, role) if role else _raw(level))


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


def _password(ctx: _Ctx) -> None:
    _resolve(ctx)
    clear = ctx.get("clear") is True
    has_password = ctx.get("password") is not None
    if clear:
        ctx.strong("remove the password")
        ctx.text(" from the public link of ")
        ctx.target()
    else:
        ctx.strong("set a password")
        ctx.text(" on the public link of ")
        ctx.target()
    if has_password:
        ctx.fact("Password", "Set (hidden here)")
    if clear and has_password:
        ctx.warn("The call both sets and removes a password, so it will be refused.")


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
    ctx.note("It can be restored from the trash.")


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
        ctx.warn("The call doesn't confirm the permanent delete, so it will be refused.")


def _version_delete(ctx: _Ctx) -> None:
    _resolve(ctx)
    n = _int(ctx.get("number"))
    ctx.strong(f"delete version {n}" if n is not None else "delete a version")
    ctx.text(" of ")
    ctx.target()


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


_SETTINGS: list[tuple[str, str, Callable[[Any], str | None]]] = [
    ("title", "Title", _str),
    (
        "status",
        "Status",
        lambda v: _pick({"final": "Final (no new versions or comments until set back to draft)", "draft": "Draft"}, v),
    ),
    (
        "visibility",
        "Who can open it",
        lambda v: _pick({"public": "Anyone with the link", "instance": "Signed-in people it's shared with"}, v),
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
        lambda v: (_names(_list(v)) if _list(v) else "None (show everything)") if isinstance(v, list) else None,
    ),
    ("readership_enabled", "Record who opens it", _on_off),
    (
        "presentation",
        "Presentation mode",
        lambda v: _pick({"off": "Off", "available": "Available", "start": "Opens straight into presentation"}, v),
    ),
    ("expires_at", "Valid until", lambda v: "No date" if v == "none" else _str(v)),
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
    ("expiry_reminder_agent_id", "Reminder digest goes to agent", lambda v: "None" if v == "none" else _str(v)),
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


_DATA_MODE = {
    "none": "Off",
    "shared": "On, everyone sees the same refreshed data",
    "viewer": "On, each reader sees their own data",
}


def _data_settings(ctx: _Ctx) -> None:
    _resolve(ctx)
    names = (
        "data_mode",
        "data_identity_user_id",
        "refresh_min_interval_s",
        "remote_allowed",
        "public_snapshot_allowed",
    )
    changing = any(ctx.has(n) for n in names)
    ctx.strong("change the live-data settings" if changing else "read the live-data settings")
    ctx.text(" of ")
    ctx.target()
    mode = ctx.get("data_mode")
    if mode is not None:
        ctx.fact("Live data", _pick(_DATA_MODE, mode) or _raw(mode))
    ctx.fact("Queries run as", _user_label(ctx, ctx.get("data_identity_user_id")))
    interval = _int(ctx.get("refresh_min_interval_s"))
    if interval is not None:
        ctx.fact("Minimum time between refreshes", _duration(interval))
    ctx.fact("Queries on remote tables allowed", _yes_no(ctx.get("remote_allowed")))
    ctx.fact("Public link may show a data snapshot", _yes_no(ctx.get("public_snapshot_allowed")))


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
    ctx.warn("Its replies are deleted with it.")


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
    ctx.fact("Decision", _str(ctx.get("title")))
    ctx.fact("Statement", _str(ctx.get("statement")))
    ctx.fact("Rationale", _str(ctx.get("rationale")))
    outcome = ctx.get("outcome")
    if outcome is not None:
        ctx.fact("Outcome", _pick(_OUTCOME, outcome) or _raw(outcome))
    ctx.fact("Decided by", _str(ctx.get("decided_by_name")) or _user_label(ctx, ctx.get("decided_by_user_id")))
    if ctx.has("decided_by_name"):
        ctx.used.add("decided_by_user_id")
    ctx.fact("Decided on", _str(ctx.get("decided_at")))
    n = _int(ctx.get("version_number"))
    ctx.fact("Version", str(n) if n is not None else None)
    threads = _list(ctx.get("source_thread_ids"))
    if threads:
        ctx.fact("Based on comments", f"{len(threads)} comment" + ("s" if len(threads) != 1 else ""))
    ctx.fact("Replaces decision", _str(ctx.get("supersedes_id")))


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
    ctx.strong("edit a decision")
    ctx.text(" on ")
    ctx.target()
    ctx.fact("Decision id", _str(ctx.get("decision_id")))
    _decision_fields(ctx)


def _decision_delete(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("delete a decision")
    ctx.text(" from ")
    ctx.target()
    ctx.fact("Decision id", _str(ctx.get("decision_id")))
    ctx.note("A decision it replaced becomes current again.")


def _decision_suggest(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("draft decisions")
    ctx.text(" for ")
    ctx.target()
    _version_suffix(ctx, "number")
    ctx.note("The drafts are suggestions; nothing is recorded until someone accepts them.")


def _access_request_decide(ctx: _Ctx) -> None:
    decision = ctx.get("decision")
    ctx.strong(_pick({"approve": "approve", "decline": "decline"}, decision) or "answer")
    ctx.text(" a request for access to an artifact")
    ctx.fact("Request id", _str(ctx.get("request_id")))


def _code_review(ctx: _Ctx) -> None:
    _resolve(ctx)
    rerun = ctx.get("rerun") is True
    ctx.strong("run the security check again" if rerun else "read the security check")
    ctx.text(" for the live data of ")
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


def _watch_remove(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("stop watching")
    ctx.text(" ")
    ctx.target()
    ctx.fact("Watch id", _str(ctx.get("watch_id")))


def _channel_fields(ctx: _Ctx) -> None:
    kind = ctx.get("target_kind")
    url, agent = _str(ctx.get("url")), _str(ctx.get("agent"))
    if kind == "url" or (kind is None and url):
        ctx.fact("Sends changes to URL", url)
    if kind == "agent" or (kind is None and agent):
        ctx.fact("Hands changes to agent", agent)
    if kind is not None and kind not in ("url", "agent"):
        ctx.fact("Target", _raw(kind))
    ctx.fact("Instruction", _str(ctx.get("instruction")))
    deliver = ctx.get("deliver_to")
    if deliver is not None:
        ctx.fact("Delivers to", _pick(_DELIVER_TO, deliver) or _raw(deliver))
    minutes = _int(ctx.get("digest_minutes"))
    if minutes is not None:
        ctx.fact("Digest", f"Every {minutes} minute" + ("s" if minutes != 1 else ""))
    active = ctx.get("active")
    if isinstance(active, bool):
        ctx.fact("Status", "Active" if active else "Paused")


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


def _webhook_add(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("add a webhook")
    ctx.text(" to ")
    ctx.target()
    ctx.fact("URL", _str(ctx.get("url")))
    _events(ctx)
    ctx.note("Changes to the artifact will be sent to this URL.")


def _webhook_remove(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("remove a webhook")
    ctx.text(" from ")
    ctx.target()
    ctx.fact("Webhook id", _str(ctx.get("webhook_id")))


def _webhook_test(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("send a test delivery")
    ctx.text(" to a webhook of ")
    ctx.target()
    ctx.fact("Webhook id", _str(ctx.get("webhook_id")))


def _webhook_test_url(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("send a test delivery")
    ctx.text(" for ")
    ctx.target()
    ctx.text(" to a URL")
    ctx.fact("URL", _str(ctx.get("url")))


def _create(ctx: _Ctx) -> None:
    title = _str(ctx.get("title"))
    ctx.strong("publish a new artifact")
    if title:
        ctx.text(" ")
        ctx.quoted(title)
    visibility = ctx.get("visibility")
    if visibility is not None:
        ctx.fact(
            "Who can open it",
            _pick({"public": "Anyone with the link", "instance": "Signed-in people it's shared with"}, visibility)
            or _raw(visibility),
        )
    ctx.fact("Design system", _str(ctx.get("design_system")))
    ctx.fact("Document type", _str(ctx.get("content_system")))
    ctx.fact("Writing style", _str(ctx.get("writing_style")))
    queries = ctx.get("queries")
    if isinstance(queries, list) and queries:
        names = [str(q.get("name")) for q in queries if isinstance(q, dict) and q.get("name")]
        ctx.fact(
            "Live data",
            f"{len(queries)} quer" + ("y" if len(queries) == 1 else "ies") + (f" ({_names(names)})" if names else ""),
        )
    ctx.fact("Summary", _str(ctx.get("summary")))
    keywords = _list(ctx.get("keywords"))
    ctx.fact("Keywords", _names(keywords) if keywords else None)
    html, markdown = ctx.get("html"), ctx.get("markdown")
    source = ctx.get("markdown_source")
    if isinstance(markdown, str) and markdown:
        body, fmt = markdown, "markdown"
    elif isinstance(html, str) and html:
        body, fmt = html, "html"
    else:
        body, fmt = None, None
    if body is not None:
        cut = len(body) > CREATE_BODY_MAX_CHARS
        ctx.body = {
            "text": body[:CREATE_BODY_MAX_CHARS] if cut else body,
            "format": fmt,
            "truncated": cut,
            "total_chars": len(body),
        }
    if isinstance(source, str) and source and fmt == "html":
        ctx.fact("Markdown source", "Kept alongside the page")
    if visibility == "public":
        ctx.warn("Anyone with the link will be able to open it, without signing in.")


def _admin_transfer(ctx: _Ctx) -> None:
    _resolve(ctx)
    ctx.strong("transfer")
    ctx.text(" ")
    ctx.target()
    ctx.strong(" to a new owner")
    ctx.fact("New owner", _user_label(ctx, ctx.get("new_owner_user_id")))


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
        ctx.strong("set the groups")
    else:
        ctx.strong("read the groups")
    ctx.text(" a service account may serve artifact live data to")
    ctx.fact("Service account", account)
    if isinstance(groups, list) and not clear:
        labels = [g for g in (_group_label(ctx, x) for x in groups) if g]
        ctx.fact("Groups", _names(labels) if labels else "None")


def _admin_gc(ctx: _Ctx) -> None:
    ctx.strong("run the artifact clean-up now")
    ctx.note("It is the same sweep the server runs on its own schedule.")


def _content_examples(ctx: _Ctx) -> None:
    ctx.strong("install the example document types and writing styles")


def _design_examples(ctx: _Ctx) -> None:
    ctx.strong("install the starter design systems")


def _bundle_fact(ctx: _Ctx, label: str = "First version") -> None:
    bundle = ctx.get("bundle")
    if isinstance(bundle, dict):
        files = bundle.get("files")
        count = len(files) if isinstance(files, (list, dict)) else None
        ctx.fact(label, f"Included ({count} file" + ("s)" if count != 1 else ")") if count is not None else "Included")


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
ACTIONS: dict[str, tuple[str, Callable[[_Ctx], None]]] = {
    "artifact_share": ("Share an artifact", _share),
    "artifact_unshare": ("Stop sharing an artifact", _unshare),
    "artifact_password": ("Change the link password", _password),
    "artifact_rotate_link": ("Replace the share link", _rotate_link),
    "artifact_trash": ("Move an artifact to the trash", _trash),
    "artifact_restore": ("Restore an artifact", _restore),
    "artifact_purge": ("Delete an artifact permanently", _purge),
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
    "artifact_access_request_decide": ("Answer an access request", _access_request_decide),
    "artifact_code_review": ("Security check for live data", _code_review),
    "artifact_watch_add": ("Watch an artifact", _watch_add),
    "artifact_watch_remove": ("Stop watching an artifact", _watch_remove),
    "artifact_watch_channel_add": ("Create a watch channel", _channel_add),
    "artifact_watch_channel_update": ("Change a watch channel", _channel_update),
    "artifact_watch_channel_remove": ("Delete a watch channel", _channel_remove),
    "artifact_watch_channel_test": ("Test a watch channel", _channel_test),
    "artifact_webhook_add": ("Add a webhook", _webhook_add),
    "artifact_webhook_remove": ("Remove a webhook", _webhook_remove),
    "artifact_webhook_test": ("Test a webhook", _webhook_test),
    "artifact_webhook_test_url": ("Test a webhook URL", _webhook_test_url),
    "artifact_create": ("Publish a new artifact", _create),
    "admin_artifacts_transfer": ("Transfer an artifact", _admin_transfer),
    "admin_artifacts_code_review": ("Approve live data", _admin_code_review),
    "admin_artifacts_audience": ("Live-data audience of a service account", _admin_audience),
    "admin_artifacts_gc": ("Clean up artifacts", _admin_gc),
    "content_system_import_examples": ("Install example document types", _content_examples),
    "design_system_import_examples": ("Install starter design systems", _design_examples),
    "design_system_create": ("Create a design system", _design_create),
    "design_system_fork": ("Copy a design system", _design_fork),
    "design_system_delete": ("Delete a design system", _design_delete),
    "design_system_version_add": ("Publish a design system version", _design_version_add),
}

#: Arguments that are secrets: never on the card, blanked in the visible
#: ``command`` before the frame fans out (web card, replay, Slack).
SECRET_ARGUMENTS: dict[str, frozenset[str]] = {"artifact_password": frozenset({"password"})}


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
    secret = SECRET_ARGUMENTS.get(name, frozenset())
    extra = [
        {"label": f"Also sets {key}", "value": _raw(args[key])}
        for key in sorted(args)
        if key not in ctx.used and key not in secret and args[key] is not None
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
        "notes": ctx.notes,
        "body": ctx.body["text"] if ctx.body else None,
        "body_format": ctx.body["format"] if ctx.body else None,
        "body_truncated": bool(ctx.body and ctx.body["truncated"]),
        "body_total_chars": ctx.body["total_chars"] if ctx.body else None,
    }


def mask_secret_arguments(frame: dict, name: str | None) -> None:
    """Blank a secret argument's value in the frame's visible ``command``
    (the engine provider's JSON). A command that is not JSON is replaced
    whole — better an empty disclosure than a password on screen."""
    secret = SECRET_ARGUMENTS.get(name or "")
    if not secret:
        return
    command = frame.get("command")
    if not isinstance(command, str) or not command.strip():
        return
    try:
        parsed = json.loads(command)
    except ValueError:
        frame["command"] = ""
        return
    if not isinstance(parsed, dict):
        frame["command"] = ""
        return
    for key in secret:
        if parsed.get(key) is not None:
            parsed[key] = MASKED
    frame["command"] = json.dumps(parsed)


__all__ = [
    "ACTIONS",
    "ACTION_APPROVAL_REASON",
    "FACT_VALUE_MAX_CHARS",
    "MASKED",
    "SECRET_ARGUMENTS",
    "build_action_preview",
    "mask_secret_arguments",
]
