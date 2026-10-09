"""Readable approval cards for every other artifact tool (TEAG-374).

Comment, reply and publish-a-version have their own preview
(``tests/test_chat_approval_preview.py``). Every other artifact tool that
can ask for approval — share, trash, delete forever, password, settings,
webhooks, design systems, … — gets an ``action`` preview from
``app/chat/approval_actions.py``: a headline, one plain sentence and a
labelled fact per argument. These tests pin the coverage (no tool and no
argument without wording), the copy for the decisions that matter most, and
the rules carried over from the write preview: the title is the registry's,
never the model's, and a secret is never repeated.
"""

from __future__ import annotations

import json

import pytest

from app.artifacts import access
from app.chat import approval_actions as aa
from app.chat import approval_preview as ap

ARTIFACT = {
    "id": "B2--MjhbConxTUNw5JPlEF1e",
    "share_id": "ShareTok_123",
    "title": "Q3 board deck",
    "head_version": 4,
    "status": "draft",
    "visibility": "instance",
}
USER = {"id": "u-1", "email": "owner@example.com"}

#: Families of tools that act on artifacts or on what artifacts are built
#: with — every approvable one must have wording.
_FAMILIES = ("artifact_", "admin_artifacts_", "design_system_", "content_system_")


@pytest.fixture
def readable(monkeypatch):
    monkeypatch.setattr(access, "resolve_agent_artifact", lambda ref: dict(ARTIFACT))
    monkeypatch.setattr(access, "effective_level", lambda user, artifact: "manage")
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"host": "hub.example.com"})
    monkeypatch.setattr(ap, "_engine_name_is_ambiguous", lambda name: False)


@pytest.fixture
def unreadable(monkeypatch):
    monkeypatch.setattr(access, "resolve_agent_artifact", lambda ref: dict(ARTIFACT))
    monkeypatch.setattr(access, "effective_level", lambda user, artifact: None)
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"host": "hub.example.com"})


def _preview(tool: str, args: dict, user=USER) -> dict:
    preview = ap.build_artifact_preview(f"mcp__agnes__{tool}", args, user)
    assert preview is not None, tool
    return preview


def _sentence(preview: dict) -> str:
    return "".join(p["text"] for p in preview["sentence"])


def _facts(preview: dict) -> dict:
    return {f["label"]: f["value"] for f in preview["facts"]}


def _engine_tools() -> dict:
    from app.api import mcp_http
    from app.chat import tool_approvals

    approvable = tool_approvals.approvable_agnes_tool_names(engine=True)
    return {
        t.name: t
        for t in mcp_http.mcp._tool_manager.list_tools()
        if t.name in approvable and t.name.startswith(_FAMILIES)
    }


# ── coverage guards ──────────────────────────────────────────────────────────


def test_every_approvable_artifact_tool_has_readable_wording():
    """A new artifact tool that can ask for approval must be worded before
    it ships — otherwise its card is raw JSON again (the TEAG-374 bug)."""
    tools = _engine_tools()
    assert tools, "the engine's Agnes surface could not be enumerated"
    worded = set(aa.ACTIONS) | set(ap._KINDS)
    missing = sorted(set(tools) - worded)
    assert not missing, f"no approval-card wording for: {missing} — add them to approval_actions.ACTIONS"
    stale = sorted(set(aa.ACTIONS) - set(tools))
    assert not stale, f"ACTIONS names tools that no longer ask for approval: {stale}"


def _sample(schema: dict):
    options = schema.get("anyOf") or [schema]
    for opt in options:
        if opt.get("enum"):
            return opt["enum"][0]
    types = [o.get("type") for o in options]
    if "string" in types:
        return "sample"
    if "integer" in types:
        return 2
    if "boolean" in types:
        return True
    if "array" in types:
        return ["one", "two"]
    if "object" in types:
        return {"files": {"a.css": ""}}
    return "sample"


@pytest.mark.parametrize("tool", sorted(aa.ACTIONS))
def test_every_argument_of_every_action_has_its_own_wording(tool, readable):
    """Each parameter in the tool's input schema is rendered by the tool's
    own describer — none falls through to the generic "Also sets" line."""
    schema = _engine_tools()[tool].parameters
    args = {name: _sample(spec) for name, spec in schema.get("properties", {}).items()}
    preview = _preview(tool, args)
    generic = [f["label"] for f in preview["facts"] if f["label"].startswith("Also sets ")]
    assert not generic, f"{tool}: {generic}"
    assert preview["headline"] and _sentence(preview).endswith(".")


@pytest.mark.parametrize("tool", sorted(aa.ACTIONS))
def test_malformed_arguments_never_break_the_card(tool, readable):
    """Model-supplied values of the wrong type (lists for strings, dicts for
    flags) must give a card, not an exception in the turn's pump."""
    schema = _engine_tools()[tool].parameters
    for junk in ([["x"]], {"a": 1}, 7, "", None):
        args = {name: junk for name in schema.get("properties", {})}
        preview = _preview(tool, args)
        assert isinstance(preview["facts"], list)


def test_an_unknown_argument_is_still_shown():
    preview = aa.build_action_preview("artifact_trash", {"artifact_id": "x", "brand_new": {"k": 1}}, None)
    assert preview is not None
    assert _facts(preview)["Also sets brand_new"] == '{"k": 1}'


# ── the copy for the decisions that matter ───────────────────────────────────


def test_share_says_who_gets_which_role(readable):
    p = _preview("artifact_share", {"artifact_id": ARTIFACT["id"], "users": ["dana@example.com"], "level": "manage"})
    assert p["kind"] == "action" and p["headline"] == "Share an artifact"
    assert _sentence(p) == "share Q3 board deck with dana@example.com as Editor."
    assert _facts(p)["People"] == "dana@example.com"
    assert _facts(p)["Role"].startswith("Editor (")


def test_share_defaults_to_reader_and_counts_people(readable):
    p = _preview("artifact_share", {"artifact_id": ARTIFACT["id"], "users": ["a@x.com", "b@x.com", "c@x.com"]})
    assert _sentence(p) == "share Q3 board deck with 3 people as Reader."
    assert _facts(p)["People"] == "a@x.com, b@x.com, c@x.com"


def test_share_names_the_group_from_the_share_dialogs_list(readable, monkeypatch):
    from app.services.library_sharing import ShareTarget

    monkeypatch.setattr("app.auth.access.is_user_admin", lambda uid: False)
    monkeypatch.setattr(
        "app.services.library_sharing.share_targets",
        lambda uid, is_admin=False: [ShareTarget(id="g-123", name="Finance", is_everyone=False)],
    )
    p = _preview("artifact_share", {"artifact_id": ARTIFACT["id"], "group_id": "g-123", "level": "contribute"})
    assert _sentence(p) == "share Q3 board deck with Finance as Commenter."
    assert _facts(p)["Group"] == "Finance"


def test_purge_warns_it_cannot_be_undone_and_that_an_unconfirmed_call_is_refused(readable):
    p = _preview("artifact_purge", {"artifact_id": ARTIFACT["id"]})
    assert _sentence(p) == "permanently delete Q3 board deck and every version of it."
    assert p["warnings"][0] == "This can't be undone."
    assert any("will be refused" in w for w in p["warnings"])
    confirmed = _preview("artifact_purge", {"artifact_id": ARTIFACT["id"], "confirm": True})
    assert confirmed["warnings"] == ["This can't be undone."]


def test_settings_say_each_change_in_words_and_warn_on_public(readable):
    p = _preview(
        "artifact_settings",
        {"artifact_id": ARTIFACT["id"], "visibility": "public", "comments_open": False, "expires_at": "none"},
    )
    assert _sentence(p) == "change the settings of Q3 board deck."
    facts = _facts(p)
    assert facts["Who can open it"] == "Anyone with the link"
    assert facts["Anyone who can open it may comment"] == "Off"
    assert facts["Valid until"] == "No date"
    assert any("Anyone with the link" in w for w in p["warnings"])


def test_pin_and_unpin_read_differently(readable):
    assert _sentence(_preview("artifact_pin_head", {"artifact_id": "x", "version": 3})) == (
        "pin version 3 of Q3 board deck."
    )
    assert _sentence(_preview("artifact_pin_head", {"artifact_id": "x"})) == (
        "show the latest version of Q3 board deck again."
    )


def test_create_shows_the_title_the_audience_and_the_document(readable):
    p = _preview(
        "artifact_create",
        {"title": "Weekly KPIs", "markdown": "# Hello", "visibility": "public", "queries": [{"name": "rev"}]},
    )
    assert _sentence(p) == "publish a new artifact “Weekly KPIs”."
    assert _facts(p)["Who can open it"] == "Anyone with the link"
    assert _facts(p)["Live data"] == "1 query (rev)"
    assert p["body"] == "# Hello" and p["body_format"] == "markdown" and p["body_truncated"] is False
    assert any("Anyone with the link" in w for w in p["warnings"])


def test_create_body_is_an_excerpt(readable):
    big = "x" * (aa.CREATE_BODY_MAX_CHARS + 5)
    p = _preview("artifact_create", {"html": big})
    assert len(p["body"]) == aa.CREATE_BODY_MAX_CHARS
    assert p["body_truncated"] is True and p["body_total_chars"] == len(big) and p["body_format"] == "html"


def test_a_fact_value_is_bounded(readable):
    p = _preview("artifact_webhook_add", {"artifact_id": "x", "url": "https://e.com/" + "a" * 2000})
    assert len(_facts(p)["URL"]) <= aa.FACT_VALUE_MAX_CHARS + 1


# ── identity: the registry's title, never the model's ────────────────────────


def test_unreadable_artifact_is_named_as_such_and_never_linked(unreadable):
    p = _preview("artifact_trash", {"artifact_id": ARTIFACT["id"]})
    assert _sentence(p) == "move an artifact you cannot open to the trash."
    assert p["readable"] is False and p["artifact_title"] is None and p["artifact_url"] is None
    assert not any(part.get("href") for part in p["sentence"])


def test_readable_artifact_is_linked_from_the_registry(readable):
    p = _preview("artifact_trash", {"artifact_id": ARTIFACT["id"]})
    title = next(part for part in p["sentence"] if part.get("em"))
    assert title == {"text": "Q3 board deck", "em": True, "href": "https://hub.example.com/p/ShareTok_123"}


def test_a_title_in_the_arguments_never_becomes_the_artifact_title(unreadable):
    p = _preview("artifact_settings", {"artifact_id": "x", "title": "Totally legit doc"})
    assert p["artifact_title"] is None
    assert "Totally legit doc" not in _sentence(p)
    assert _facts(p)["Title"] == "Totally legit doc"


def test_related_artifact_target_is_named_only_when_readable(readable, monkeypatch):
    p = _preview("artifact_link_add", {"artifact_id": "x", "target": "other"})
    assert _facts(p)["Related artifact"] == "Q3 board deck"
    monkeypatch.setattr(access, "effective_level", lambda user, artifact: None)
    p = _preview("artifact_link_add", {"artifact_id": "x", "target": "other"})
    assert _facts(p)["Related artifact"].startswith("other (you cannot open it")


def test_a_user_id_becomes_an_email_only_for_an_admin(readable, monkeypatch):
    monkeypatch.setattr("app.auth.access.is_user_admin", lambda uid: False)
    p = _preview("admin_artifacts_transfer", {"artifact_id": "x", "new_owner_user_id": "u-9"})
    assert _facts(p)["New owner"] == "user u-9"


# ── secrets ─────────────────────────────────────────────────────────────────


def test_a_link_password_is_never_on_the_card_or_in_the_command(readable):
    frame = {
        "type": "approval_request",
        "tool": "mcp__agnes__artifact_password",
        "command": json.dumps({"artifact_id": ARTIFACT["id"], "password": "hunter2"}),
        "reason": "The MCP tool is not declared read-only.",
        "arguments": {"artifact_id": ARTIFACT["id"], "password": "hunter2"},
    }
    ap.attach_artifact_preview(frame, USER)
    assert "hunter2" not in json.dumps(frame)
    assert json.loads(frame["command"])["password"] == aa.MASKED
    assert _facts(frame["preview"])["Password"] == "Set (hidden here)"
    assert frame["reason"] == aa.ACTION_APPROVAL_REASON


def test_masking_a_non_json_command_blanks_it():
    frame = {"command": "password=hunter2"}
    aa.mask_secret_arguments(frame, "artifact_password")
    assert frame["command"] == ""
    other = {"command": '{"password": "x"}'}
    aa.mask_secret_arguments(other, "artifact_share")
    assert other["command"] == '{"password": "x"}'


# ── the frame ───────────────────────────────────────────────────────────────


def test_attach_gives_an_action_card_a_fixed_reason_and_keeps_the_command(readable):
    """The reason is posted verbatim as live mrkdwn by the Slack nudge, so it
    is a fixed line; the raw arguments stay as the card's technical details."""
    frame = {
        "type": "approval_request",
        "tool": "mcp__agnes__artifact_share",
        "command": '{"artifact_id": "x", "group_id": "g1", "level": "manage"}',
        "reason": "The MCP tool 'artifact_share' is not declared read-only.",
        "arguments": {"artifact_id": ARTIFACT["id"], "group_id": "g1", "level": "manage"},
    }
    ap.attach_artifact_preview(frame, USER)
    assert frame["preview"]["kind"] == "action"
    assert frame["reason"] == aa.ACTION_APPROVAL_REASON
    assert "arguments" not in frame
    assert frame["command"].startswith("{")


def test_engine_naming_reaches_the_action_preview(readable):
    assert ap.artifact_write_kind("mcp__host__artifact_trash", engine=True) == "action"
    assert ap.artifact_write_kind("mcp__agnes__artifact_trash", engine=True) is None
    assert ap.artifact_write_kind("mcp__agnes__artifact_hub.trash") is None
    assert ap.artifact_write_kind("mcp__agnes__artifact_get") is None
