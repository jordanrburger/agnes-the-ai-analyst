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
_FAMILIES = (
    "artifact_",
    "admin_artifacts_",
    "design_system_",
    "content_system_",
    "personal_agent_",
    "decision_request_",
    "workflow_update",
)


class _FakeWorkflows:
    def __init__(self, versions: dict[int, dict], *, missing_base: bool = False):
        self.versions = versions
        self.missing_base = missing_base
        self.reads: list[str] = []

    def get(self, artifact_id):
        self.reads.append("get")
        return {"artifact_id": artifact_id, "owner_user_id": "u-owner"} if self.versions else None

    def latest_version(self, artifact_id):
        self.reads.append("latest")
        n = max(self.versions)
        return {"version_number": n, "definition": self.versions[n]}

    def get_version(self, artifact_id, number):
        self.reads.append(f"version {number}")
        if self.missing_base or number not in self.versions:
            return None
        return {"version_number": number, "definition": self.versions[number]}


@pytest.fixture
def readable(monkeypatch):
    monkeypatch.setattr(access, "resolve_agent_artifact", lambda ref: dict(ARTIFACT))
    monkeypatch.setattr(access, "effective_level", lambda user, artifact: "manage")
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"host": "hub.example.com"})
    monkeypatch.setattr(ap, "_engine_name_is_ambiguous", lambda name: False)
    monkeypatch.setattr("src.repositories.workflows_repo", lambda: _FakeWorkflows({}))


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


def test_share_end_only_names_the_end_and_keeps_the_role(readable):
    p = _preview(
        "artifact_share",
        {"artifact_id": ARTIFACT["id"], "users": ["a@x.com"], "ends_at": "2026-12-31T00:00:00+01:00"},
    )
    assert _sentence(p) == "set when access to Q3 board deck ends for a@x.com."
    assert _facts(p)["Access ends"] == "2026-12-31T00:00:00+01:00"
    assert "Role" not in _facts(p)
    cleared = _preview("artifact_share", {"artifact_id": ARTIFACT["id"], "group_id": "everyone", "ends_at": "none"})
    assert _facts(cleared)["Access ends"] == "No end date"
    assert cleared["warnings"] == ["Everyone signed in keeps access with no end date."]


def test_share_end_only_says_people_without_access_get_reader(readable):
    p = _preview("artifact_share", {"artifact_id": ARTIFACT["id"], "users": ["new@example.com"], "ends_at": "none"})
    assert "People or groups named who cannot open it yet get Reader access." in p["notes"]
    everyone = _preview("artifact_share", {"artifact_id": ARTIFACT["id"], "group_id": "everyone", "ends_at": "none"})
    assert "People or groups named who cannot open it yet get Reader access." not in everyone["notes"]


def test_settings_name_the_everyone_and_public_link_ends(readable):
    p = _preview(
        "artifact_settings",
        {"artifact_id": ARTIFACT["id"], "everyone_ends_at": "2026-12-31T00:00:00+01:00", "public_link_ends_at": "none"},
    )
    assert _facts(p)["Access for Everyone ends"] == "2026-12-31T00:00:00+01:00"
    assert _facts(p)["Public link works until"] == "No end date"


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
    assert p["refusals"] == ["it doesn't confirm the permanent delete"]
    confirmed = _preview("artifact_purge", {"artifact_id": ARTIFACT["id"], "confirm": True})
    assert confirmed["warnings"] == ["This can't be undone."] and confirmed["refusals"] == []


def test_settings_say_each_change_in_words_and_warn_on_public(readable):
    p = _preview(
        "artifact_settings",
        {"artifact_id": ARTIFACT["id"], "visibility": "public", "comments_open": False, "expires_at": "none"},
    )
    assert _sentence(p) == "change the settings of Q3 board deck."
    facts = _facts(p)
    assert facts["Who can open it"] == "Anyone with the link, without signing in"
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
    assert _facts(p)["Who can open it"] == "Anyone with the link, without signing in"
    assert _facts(p)["Live data"] == "1 query (rev)"
    assert p["body"] == "# Hello" and p["body_format"] == "markdown" and p["body_truncated"] is False
    assert any("Anyone with the link" in w for w in p["warnings"])


_LOOSE = {
    "data_mode": "shared",
    "public_snapshot_allowed": "true",
    "remote_allowed": "yes",
    "refresh_min_interval_s": 3600.0,
}
_STRICT = {
    "data_mode": "shared",
    "public_snapshot_allowed": True,
    "remote_allowed": True,
    "refresh_min_interval_s": 3600,
}


@pytest.mark.parametrize(
    ("tool", "loose", "strict"),
    [
        ("artifact_create", {"data_settings": _LOOSE}, {"data_settings": _STRICT}),
        ("artifact_create", {"data_settings": json.dumps(_LOOSE)}, {"data_settings": _STRICT}),
        (
            "artifact_data_settings",
            {"artifact_id": ARTIFACT["id"], **_LOOSE},
            {"artifact_id": ARTIFACT["id"], **_STRICT},
        ),
    ],
)
def test_live_data_settings_on_the_card_read_values_the_way_the_api_will(readable, tool, loose, strict):
    shown, expected = _preview(tool, loose), _preview(tool, strict)
    assert _facts(shown) == _facts(expected)
    assert shown["warnings"] == expected["warnings"] and expected["warnings"]


def test_an_unknown_live_data_setting_on_create_is_named_as_a_refusal(readable):
    known = _preview("artifact_create", {"markdown": "# KPIs", "data_settings": {"data_mode": "viewer"}})
    typo = _preview(
        "artifact_create",
        {"markdown": "# KPIs", "data_settings": {"data_mode": "viewer", "refresh_min_intervals_s": 7200}},
    )
    assert known["refusals"] == []
    assert len(typo["refusals"]) == 1 and "refresh_min_intervals_s" in typo["refusals"][0]


def test_create_body_is_an_excerpt(readable):
    big = "x" * (aa.CREATE_BODY_MAX_CHARS + 5)
    p = _preview("artifact_create", {"html": big})
    assert len(p["body"]) == aa.CREATE_BODY_MAX_CHARS
    assert p["body_truncated"] is True and p["body_total_chars"] == len(big) and p["body_format"] == "html"


def test_a_fact_value_is_bounded(readable):
    p = _preview("artifact_webhook_add", {"artifact_id": "x", "url": "https://e.com/" + "a" * 2000})
    assert len(_facts(p)["Address"]) <= aa.FACT_VALUE_MAX_CHARS + 1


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
    # Never a raw id on the card for someone who cannot look users up.
    assert "u-9" not in _facts(p)["New owner"]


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


_HEADER_TOOLS = {
    "artifact_webhook_add": {"artifact_id": "x", "url": "https://hooks.example.com/in"},
    "artifact_webhook_test_url": {"artifact_id": "x", "url": "https://hooks.example.com/in"},
    "artifact_watch_channel_add": {"name": "n", "target_kind": "url", "url": "https://hooks.example.com/in"},
    "artifact_watch_channel_update": {"channel": "n"},
}
_CREDENTIAL = "Bearer synthetic-test-credential-4722"


@pytest.mark.parametrize("tool", sorted(_HEADER_TOOLS))
def test_an_auth_header_value_is_never_on_the_card_or_in_the_frames(tool, readable):
    args = {**_HEADER_TOOLS[tool], "header_name": "Authorization", "header_value": _CREDENTIAL}
    facts = _facts(_preview(tool, args))
    assert facts["Auth header"] == "Authorization (value hidden)"
    assert _CREDENTIAL not in json.dumps(_preview(tool, args))

    frame = {
        "type": "approval_request",
        "tool": f"mcp__agnes__{tool}",
        "command": json.dumps(args),
        "arguments": dict(args),
        "args": dict(args),
    }
    ap.attach_artifact_preview(frame, USER)
    assert _CREDENTIAL not in json.dumps(frame)
    assert json.loads(frame["command"])["header_value"] == aa.MASKED
    assert json.loads(frame["command"])["header_name"] == "Authorization"


def test_clearing_a_channel_auth_header_is_worded(readable):
    facts = _facts(_preview("artifact_watch_channel_update", {"channel": "n", "clear_header": True}))
    assert facts["Auth header"] == "Removes the auth header"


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


# ── reviewer findings (TEAG-374 review pass) ────────────────────────────────


def test_webhook_says_where_data_goes_and_what_is_sent_by_default(readable):
    p = _preview("artifact_webhook_add", {"artifact_id": "x", "url": "https://hooks.example.com/in"})
    assert p["headline"] == "Send updates to another service"
    assert _sentence(p) == "send updates about Q3 board deck to hooks.example.com."
    # Omitted events default to read/version/comment — reads included.
    assert _facts(p)["Sends an update when"] == (
        "someone opens it, a new version is published, a comment is added or changed"
    )
    assert any("outside address" in w for w in p["warnings"])


def test_access_request_names_the_person_and_the_artifact(readable, monkeypatch):
    from src.artifacts import access_requests

    class Repo:
        def get(self, rid):
            return {"id": rid, "artifact_id": ARTIFACT["id"], "requester_user_id": "u-7", "message": "Need it for Q3"}

    class Arts:
        def get(self, aid):
            return dict(ARTIFACT, owner_user_id=USER["id"])

    class Users:
        def get_by_id(self, uid):
            return {"id": uid, "name": "Dana Lee", "email": "dana@example.com"}

    monkeypatch.setattr(access_requests, "_repo", lambda: Repo())
    monkeypatch.setattr(access_requests, "_artifacts", lambda: Arts())
    monkeypatch.setattr(access_requests, "_may_decide", lambda artifact, user: True)
    monkeypatch.setattr("src.repositories.users_repo", lambda: Users())
    p = _preview("artifact_access_request_decide", {"request_id": "r-1", "decision": "approve"})
    assert _sentence(p) == "give Dana Lee (dana@example.com) Reader access to Q3 board deck."
    assert _facts(p)["Their message"] == "Need it for Q3"
    # Someone who may not decide it learns nothing about it.
    monkeypatch.setattr(access_requests, "_may_decide", lambda artifact, user: False)
    p = _preview("artifact_access_request_decide", {"request_id": "r-1", "decision": "approve"})
    assert "Dana" not in _sentence(p) and "Their message" not in _facts(p)
    assert p["artifact_title"] is None


def test_version_delete_and_public_reach_are_flagged(readable):
    assert _preview("artifact_version_delete", {"artifact_id": "x", "number": 2})["warnings"] == [
        "This can't be undone."
    ]
    p = _preview("artifact_share", {"artifact_id": "x", "group_id": "everyone"})
    assert "everyone signed in" in _sentence(p)
    assert "Everyone signed in will be able to open it." in p["warnings"]
    p = _preview("artifact_data_settings", {"artifact_id": "x", "public_snapshot_allowed": True})
    assert any("public link" in w for w in p["warnings"])


def test_password_card_names_the_action_and_refuses_a_non_public_link(readable, monkeypatch):
    monkeypatch.setattr(access, "resolve_agent_artifact", lambda ref: dict(ARTIFACT, visibility="instance"))
    p = _preview("artifact_password", {"artifact_id": "x", "password": "pw"})
    assert p["headline"] == "Set a link password"
    assert p["refusals"] and "not public" in p["refusals"][0]
    assert _preview("artifact_password", {"artifact_id": "x", "clear": True})["headline"] == "Remove the link password"


def test_the_native_runners_command_keeps_its_shape_with_the_password_masked():
    frame = {"command": 'artifact_password({"artifact_id": "x", "password": "hunter2"})'}
    aa.mask_secret_arguments(frame, "artifact_password")
    assert frame["command"].startswith("artifact_password(") and "hunter2" not in frame["command"]
    assert json.loads(frame["command"][len("artifact_password(") : -1])["password"] == aa.MASKED
    cut = {"command": 'artifact_password({"artifact_id": "x", "password": "hunt'}
    aa.mask_secret_arguments(cut, "artifact_password")
    assert "hunt" not in cut["command"]
    assert cut["command"] == "artifact_password(arguments hidden: they include a secret)"


def test_the_tool_row_frame_is_masked_without_touching_the_providers_dict():
    args = {"artifact_id": "x", "password": "hunter2"}
    frame = {"type": "tool_call", "tool": "mcp__host__artifact_password", "args": args}
    aa.mask_secret_arguments(frame, "artifact_password")
    assert frame["args"]["password"] == aa.MASKED
    assert args["password"] == "hunter2", "a provider may still hold the original dict"


def test_previewable_name_needs_no_registry(monkeypatch):
    """The pump's on-loop check is a pure name lookup; the registry-reading
    ambiguity rule runs later, in the worker thread."""

    def boom():
        raise AssertionError("registry read on the event loop")

    monkeypatch.setattr("app.chat.tool_approvals._passthrough_index", boom)
    assert ap.previewable_name("mcp__host__artifact_trash", engine=True)
    assert not ap.previewable_name("mcp__host__artifact_get", engine=True)


def _distinct_sample(spec: dict):
    """A value for one argument that differs from its default, so setting it
    must change the card."""
    options = spec.get("anyOf") or [spec]
    for opt in options:
        if opt.get("enum"):
            enum = [e for e in opt["enum"] if e != spec.get("default")]
            return enum[-1]
    if isinstance(spec.get("default"), bool) and any(opt.get("type") == "boolean" for opt in options):
        return not spec["default"]
    return _sample(spec)


def _card(preview: dict) -> str:
    keys = ("sentence", "facts", "warnings", "refusals", "notes", "body", "headline", "markdown_source", "queries")
    return json.dumps({k: preview.get(k) for k in keys}, sort_keys=True)


@pytest.mark.parametrize("tool", sorted(aa.ACTIONS))
def test_every_argument_visibly_changes_the_card(tool, readable):
    """Stronger than "no Also sets line": a describer that READS an argument
    but renders nothing would pass that guard. Setting any one argument must
    change what the approver sees. Pure lookup keys whose label resolves from
    the registry (and so may legitimately render nothing when unresolvable)
    are listed explicitly."""
    lookup_only = {
        ("artifact_webhook_remove", "webhook_id"),
        ("artifact_webhook_test", "webhook_id"),
        ("artifact_watch_remove", "watch_id"),
        ("artifact_watch_update", "watch_id"),
        ("artifact_decision_update", "decision_id"),
        ("artifact_decision_delete", "decision_id"),
        ("artifact_comment_delete", "thread_id"),
        ("artifact_comment_status", "thread_id"),
        ("artifact_access_request_decide", "request_id"),
        ("artifact_transfer_accept", "transfer_id"),
        ("artifact_transfer_decline", "transfer_id"),
        ("artifact_transfer_cancel", "transfer_id"),
        ("artifact_link_add", "target"),
        ("artifact_link_remove", "target"),
        ("workflow_update", "definition"),
        ("workflow_update", "yaml"),
    }
    schema = _engine_tools()[tool].parameters
    props = schema.get("properties", {})
    required = set(schema.get("required", []))
    base = {n: _distinct_sample(props[n]) for n in required}
    silent = []
    for name, spec in props.items():
        if name in required or name == "artifact_id" or (tool, name) in lookup_only:
            continue
        with_it = dict(base, **{name: _distinct_sample(spec)})
        if _card(_preview(tool, with_it)) == _card(_preview(tool, base)):
            silent.append(name)
    assert not silent, f"{tool}: setting {silent} changes nothing on the card"


# ── PR review (Devin) ───────────────────────────────────────────────────────


def test_create_shows_each_querys_sql_and_the_markdown_export(readable):
    """The raw command is cut at 2 000 characters, so after a long document
    the card is the only place the SQL and the Markdown export are visible."""
    p = _preview(
        "artifact_create",
        {
            "html": "<p>" + "x" * 3000 + "</p>",
            "markdown_source": "# Export",
            "queries": [{"name": "revenue", "sql": "select * from sales", "max_rows": 500, "description": "Q3"}],
        },
    )
    assert p["queries"] == [
        {"name": "revenue", "sql": "select * from sales", "sql_truncated": False, "description": "Q3", "max_rows": 500}
    ]
    assert p["markdown_source"] == "# Export" and p["markdown_source_truncated"] is False


def test_a_design_system_bundle_is_shown_not_counted(readable):
    p = _preview("design_system_version_add", {"ref": "acme", "bundle": {"color": {"brand": {"$value": "#123456"}}}})
    assert '"$value": "#123456"' in p["body"] and p["body_format"] == "text" and p["body_label"] == "The bundle"


def test_a_named_decider_and_a_linked_account_are_both_shown(readable, monkeypatch):
    monkeypatch.setattr("app.auth.access.is_user_admin", lambda uid: False)
    p = _preview(
        "artifact_decision_add",
        {"artifact_id": "x", "title": "T", "decided_by_name": "Dana", "decided_by_user_id": "u-42"},
    )
    facts = _facts(p)
    assert facts["Decided by"] == "Dana" and "Linked account" in facts


def test_setting_and_clearing_a_password_in_one_call_is_refused_as_the_tool_does(readable):
    """The tool raises unless exactly one of `password` / `clear` is given,
    so the card says this call will fail."""
    p = _preview("artifact_password", {"artifact_id": "x", "password": "pw", "clear": True})
    assert p["refusals"] == ["it both sets and removes a password"]


def test_a_password_in_an_unexpected_or_nested_field_is_hidden_everywhere(readable):
    """Masking is an allowlist for the password tool: only `artifact_id` and
    `clear` are shown, so a credential the model puts anywhere else never
    reaches the card, the command, the tool row or the replay."""
    args = {"artifact_id": "x", "password": "hunter2", "pwd": "hunter2", "extra": {"secret": "hunter2"}}
    frame = {
        "type": "approval_request",
        "tool": "mcp__agnes__artifact_password",
        "command": json.dumps(args),
        "arguments": dict(args),
    }
    ap.attach_artifact_preview(frame, USER)
    assert "hunter2" not in json.dumps(frame)
    assert json.loads(frame["command"])["artifact_id"] == "x"
    assert _facts(frame["preview"])["Also sets pwd"] == aa.MASKED
    row = {"type": "tool_call", "tool": "mcp__agnes__artifact_password", "args": dict(args)}
    aa.mask_secret_arguments(row, "artifact_password")
    assert "hunter2" not in json.dumps(row) and row["args"]["artifact_id"] == "x"


_NO_DISCLOSURE = {"acknowledgements_required": [], "blocked": []}


def _wf_definition(**changes) -> dict:
    base = {
        "workflow": "weekly",
        "goal": "Report the weekly count",
        "trigger": {"manual": True},
        "bindings": {"channel": {"slack_channel": "#a"}},
        "do": [
            {"count": {"call": "agnes.query", "input": {"sql": "select count(*) n from t"}}},
            {
                "post": {
                    "call": "slack.post_message",
                    "input": {"channel": "$bindings.channel", "text": "Customer count: $count.output.rows.0.0"},
                    "approval": "none",
                }
            },
        ],
    }
    base.update(changes)
    return base


@pytest.fixture
def workflow_world(readable, monkeypatch):
    from app.chat import workflow_update_preview as wup
    from src.workflows.validator import ValidationResult

    monkeypatch.setattr(
        wup,
        "_validate",
        lambda raw, owner, artifact_id, actor: ValidationResult(
            normalized=raw, digest="sha256:x", disclosure=_NO_DISCLOSURE
        ),
    )

    def install(versions: dict[int, dict], **kwargs) -> _FakeWorkflows:
        repo = _FakeWorkflows(versions, **kwargs)
        monkeypatch.setattr("src.repositories.workflows_repo", lambda: repo)
        return repo

    return install


def _update(definition: dict, base: int = 1, **extra) -> dict:
    args = {"artifact_id": ARTIFACT["id"], "base_version": base, "definition": definition, **extra}
    return _preview("workflow_update", args)


def test_a_version_save_says_it_saves_a_new_version_and_keeps_the_agents_words_apart(workflow_world):
    workflow_world({1: _wf_definition()})
    p = _update(_wf_definition(goal="Report the count every week"), note="Reworded the goal")
    assert _sentence(p) == "save a new version of Q3 board deck, based on version 1."
    assert p["headline"] == "Save a new version of Q3 board deck, based on version 1"
    assert p["notes"][0] == "Saves a new version. Does not activate or run it."
    facts = _facts(p)
    assert facts["Agent's explanation"] == "Reworded the goal"
    assert facts["Goal changed"] == "Report the weekly count -> Report the count every week"
    assert p["refusals"] == [] and p["warnings"] == []
    assert not [f for f in p["facts"] if f["label"].startswith("Also sets")]


def test_a_session_that_cannot_edit_the_workflow_never_sees_its_definition(workflow_world, monkeypatch):
    repo = workflow_world({1: _wf_definition()})
    monkeypatch.setattr(access, "effective_level", lambda user, artifact: None)
    p = _update(_wf_definition(goal="Secret plan"))
    assert repo.reads == []
    assert p["readable"] is False and p["refusals"] == ["it names a workflow you cannot open"]
    assert "weekly" not in json.dumps(p) and "Secret plan" not in json.dumps(p)

    monkeypatch.setattr(access, "effective_level", lambda user, artifact: "read")
    p = _update(_wf_definition(goal="Secret plan"))
    assert repo.reads == []
    assert p["refusals"] == ["you cannot edit this workflow"]
    assert not [f for f in p["facts"] if f["label"] in ("Step", "Step added", "Goal changed")]
    assert not any(w.startswith("Could not compare") for w in p["warnings"])


def test_a_stale_base_says_the_save_will_be_refused(workflow_world):
    workflow_world({1: _wf_definition(), 2: _wf_definition(goal="Newer")})
    p = _update(_wf_definition(), base=1)
    assert "Version 1 is no longer the latest (latest is 2); this save will be refused" in p["refusals"]


def test_reordering_steps_and_changing_a_binding_are_listed(workflow_world):
    workflow_world({1: _wf_definition()})
    base = _wf_definition()
    reordered = _wf_definition(bindings={"channel": {"slack_channel": "#other"}}, do=list(reversed(base["do"])))
    facts = _facts(_update(reordered))
    assert "post, count" in facts["Step order changed"]
    assert "#a" in facts["Binding changed"] and "#other" in facts["Binding changed"]


def test_an_outgoing_input_change_shows_old_and_new_text(workflow_world):
    workflow_world({1: _wf_definition()})
    changed = _wf_definition()
    changed["do"][1]["post"]["input"]["text"] = "$emails.output.rows"
    p = _update(changed)
    rows = [f["value"] for f in p["facts"] if f["label"] == "Step changed"]
    assert rows == ["post: input text: Customer count: $count.output.rows.0.0 -> $emails.output.rows"]


def test_an_unreadable_base_is_a_fallback_that_says_so_and_differs_from_a_refusal(workflow_world):
    workflow_world({1: _wf_definition()}, missing_base=True)
    p = _update(_wf_definition())
    assert "Could not compare with version 1; showing the proposed definition." in p["warnings"]
    steps = [f["value"] for f in p["facts"] if f["label"] == "Step"]
    assert [v.split(":")[0] for v in steps] == ["count", "post"]
    assert p["refusals"] == []


def test_the_change_list_is_bounded_with_a_count_of_the_rest(workflow_world):
    workflow_world({1: _wf_definition()})
    many = _wf_definition(do=[{f"s{i}": {"call": "agnes.query", "input": {"sql": "select 1"}}} for i in range(60)])
    p = _update(many)
    assert len(p["facts"]) <= 41
    assert "More changes" in _facts(p)


def _stub_validate(monkeypatch, disclosures: dict[str, dict] | None = None, error=None):
    from app.chat import workflow_update_preview as wup
    from src.workflows.validator import ValidationResult

    def validate(raw, owner, artifact_id, actor):
        if error is not None:
            raise error
        return ValidationResult(
            normalized=raw, digest="sha256:x", disclosure=(disclosures or {}).get(raw.get("goal"), _NO_DISCLOSURE)
        )

    monkeypatch.setattr(wup, "_validate", validate)


def test_a_long_input_that_differs_only_at_the_end_shows_the_changed_tail(workflow_world):
    old = _wf_definition()
    old["do"][1]["post"]["input"]["text"] = "x" * 160 + " old tail"
    workflow_world({1: old})
    new = _wf_definition()
    new["do"][1]["post"]["input"]["text"] = "x" * 160 + " new tail"
    rows = [f["value"] for f in _update(new)["facts"] if f["label"] == "Step changed"]
    assert len(rows) == 1 and "old tail ->" in rows[0] and rows[0].endswith("new tail")


def test_an_added_send_step_shows_its_text_destination_and_position(workflow_world):
    old = _wf_definition(do=_wf_definition()["do"][:1])
    workflow_world({1: old})
    new = _wf_definition()
    new["do"][1]["post"]["input"]["text"] = "$customers.output.rows"
    facts = [(f["label"], f["value"]) for f in _update(new)["facts"]]
    added = next(value for label, value in facts if label == "Step added")
    assert "slack.post_message" in added and "after step count" in added
    inputs = [value for label, value in facts if label == "Step added input"]
    assert any("$customers.output.rows" in value for value in inputs)
    assert any("#a" in value for value in inputs)


def test_a_trigger_change_is_never_shown_as_identical_before_and_after(workflow_world):
    def event(site):
        return {"event": {"jira": "issue_created", "site": site, "project": "SUP"}}

    workflow_world({1: _wf_definition(trigger=event("a.atlassian.net"))})
    site = _facts(_update(_wf_definition(trigger=event("b.atlassian.net"))))["Trigger changed"]
    assert "on a.atlassian.net" in site and "on b.atlassian.net" in site


def test_a_blocked_audience_is_listed_as_blocking_activation(workflow_world, monkeypatch):
    pair = {
        "source": {"kind": "agnes_table", "binding": None, "value": "customers"},
        "destination": {"kind": "slack_channel", "binding": "channel"},
    }
    _stub_validate(monkeypatch, {"Wider": {"acknowledgements_required": [], "blocked": [pair]}})
    workflow_world({1: _wf_definition()})
    facts = _facts(_update(_wf_definition(goal="Wider")))
    assert facts["Blocking audience added"] == "slack_channel #a may see agnes_table customers; this blocks activation"


def test_the_riskiest_changes_survive_the_cap_and_the_omission_names_the_rest(workflow_world):
    old = _wf_definition(do=[{"many": {"call": "agnes.query", "input": {f"k{i:02d}": "a" for i in range(42)}}}])
    workflow_world({1: old})
    new = _wf_definition(
        bindings={"channel": {"slack_channel": "#other"}},
        do=[{"many": {"call": "agnes.query", "input": {f"k{i:02d}": "b" for i in range(42)}}}],
    )
    p = _update(new)
    assert p["facts"][0]["label"] == "Binding changed"
    assert len([f for f in p["facts"] if f["label"] == "Step changed"]) < 42
    assert "Step changed" in _facts(p)["More changes"]


def test_a_huge_key_in_a_refused_definition_is_clipped(workflow_world, monkeypatch):
    from app.chat import workflow_update_preview as wup
    from src.workflows.validator import Issue, ValidationResult

    workflow_world({1: _wf_definition()})
    huge = "x" * 100_000
    monkeypatch.setattr(
        wup, "_validate", lambda raw, owner, aid, actor: ValidationResult(errors=[Issue("schema", huge, huge)])
    )
    p = _update({huge: 1})
    assert len(p["refusals"][0]) < 1500 and "more characters not shown" in p["refusals"][0]
    assert len(json.dumps(p)) < 20_000


def test_an_internal_failure_is_a_neutral_warning_not_a_refusal(workflow_world, monkeypatch):
    workflow_world({1: _wf_definition()})
    _stub_validate(monkeypatch, error=RuntimeError("boom"))
    p = _update(_wf_definition())
    assert p["refusals"] == []
    assert "Could not build a readable summary; check the raw arguments." in p["warnings"]
    assert p["notes"][0] == "Saves a new version. Does not activate or run it."


def test_the_real_validator_drives_the_preview(readable, monkeypatch):
    from pathlib import Path

    from app.chat import workflow_update_preview as wup
    from src.workflows.canonical import parse_definition_text
    from src.workflows.validator import ValidationContext, validate_definition

    raw = parse_definition_text(
        (Path(__file__).parent / "fixtures" / "workflows" / "linear_watch.yaml").read_text(encoding="utf-8")
    )
    old = validate_definition(raw).normalized
    repo = _FakeWorkflows({1: old})
    monkeypatch.setattr("src.repositories.workflows_repo", lambda: repo)
    monkeypatch.setattr(
        wup, "_validate", lambda r, owner, aid, actor: validate_definition(r, ValidationContext(owner_user_id=owner))
    )
    changed = json.loads(json.dumps(raw))
    changed["bindings"]["channel"] = {"slack_channel": "#elsewhere"}
    changed["do"][3]["route"]["switch"][0]["do"][0]["notify"]["input"]["text"] = "Problem: $assess.output.quotes"
    p = _update(changed)
    facts = _facts(p)
    assert p["refusals"] == []
    assert "#support-alerts" in facts["Binding changed"] and "#elsewhere" in facts["Binding changed"]
    assert "Potential audience added" in facts and "#elsewhere" in facts["Potential audience added"]
    assert any(f["label"] == "Step changed" and "input text" in f["value"] for f in p["facts"])


def test_long_binding_values_that_differ_only_at_the_end_show_the_tail_and_the_audience_change(
    workflow_world, monkeypatch
):
    pair = {
        "source": {"kind": "agnes_table", "binding": None, "value": "customers"},
        "destination": {"kind": "slack_channel", "binding": "channel"},
    }
    _stub_validate(monkeypatch, {"Report the weekly count": {"acknowledgements_required": [pair], "blocked": []}})
    workflow_world({1: _wf_definition(bindings={"channel": {"slack_channel": "#" + "a" * 80 + "x"}})})
    p = _update(_wf_definition(bindings={"channel": {"slack_channel": "#" + "a" * 80 + "y"}}))
    facts = _facts(p)
    assert facts["Binding changed"].startswith("channel: slack_channel #" + "a" * 80 + "x -> ")
    assert facts["Binding changed"].endswith("a" * 80 + "y")
    assert facts["Potential audience added"].startswith("slack_channel #" + "a" * 80 + "y may see")
    assert facts["Potential audience removed"].startswith("slack_channel #" + "a" * 80 + "x may see")


def _human_step(who: str) -> dict:
    return {"ask": {"human": who, "task": "Approve the numbers"}}


def test_an_added_human_step_names_who_receives_the_task(workflow_world):
    bindings = {"alice": {"person": "alice@example.com"}, "bob": {"person": "bob@example.com"}}
    old = _wf_definition(bindings=bindings)
    workflow_world({1: old})
    added = _wf_definition(bindings=bindings, do=[*old["do"], _human_step("$bindings.alice")])
    text = _facts(_update(added))["Step added"]
    assert "alice@example.com" in text and "after step post" in text

    workflow_world({1: added})
    moved = _wf_definition(bindings=bindings, do=[*old["do"], _human_step("$bindings.bob")])
    changed = [f["value"] for f in _update(moved)["facts"] if f["label"] == "Step changed"]
    assert len(changed) == 1 and "alice@example.com" in changed[0] and "bob@example.com" in changed[0]


def test_form_fields_and_submitters_are_compared_separately(workflow_world):
    def form(kind, by):
        return {"form": {"fields": {"title": kind}, "by": by}}

    workflow_world({1: _wf_definition(trigger=form("string", ["$bindings.alice"]))})
    facts = _facts(_update(_wf_definition(trigger=form("number", ["$bindings.bob"]))))
    assert facts["Form field changed"] == "title: string -> number"
    assert facts["Form submitters changed"] == "$bindings.alice -> $bindings.bob"


def test_an_added_branch_shows_its_condition_so_true_and_false_differ(workflow_world):
    old = _wf_definition(do=_wf_definition()["do"][:1])
    workflow_world({1: old})

    def gate(condition):
        step = {"gate": {"switch": [{"when": condition, "do": [{"inner": {"call": "agnes.query", "input": {}}}]}]}}
        return _wf_definition(do=[*old["do"], step])

    lines = {
        condition: [f["value"] for f in _update(gate(condition))["facts"] if f["label"] == "Step added setting"]
        for condition in (True, False)
    }
    assert lines[True] != lines[False]
    assert "when true" in lines[True][0] and "when false" in lines[False][0]


def test_whitespace_in_executable_text_is_shown_not_collapsed(workflow_world):
    old = _wf_definition()
    old["do"][0]["count"]["input"]["sql"] = "select 1"
    workflow_world({1: old})
    new = _wf_definition()
    new["do"][0]["count"]["input"]["sql"] = "select  1\n"
    rows = [f["value"] for f in _update(new)["facts"] if f["label"] == "Step changed"]
    assert rows == ["count: input sql: select 1 -> select··1\\n"]


def test_literal_markers_and_backslashes_never_look_like_encoded_whitespace(workflow_world):
    old = _wf_definition()
    old["do"][0]["count"]["input"]["sql"] = "SELECT 'a  b' -- x\n"
    workflow_world({1: old})
    new = _wf_definition()
    new["do"][0]["count"]["input"]["sql"] = "SELECT 'a\u00b7\u00b7b' -- x\\n"
    rows = [f["value"] for f in _update(new)["facts"] if f["label"] == "Step changed"]
    before, after = rows[0].split(": input sql: ", 1)[1].split(" -> ")
    assert before != after


def test_an_added_fork_names_the_steps_that_run_in_parallel(workflow_world):
    old = _wf_definition()
    workflow_world({1: old})
    first, *rest = old["do"]
    new = _wf_definition(do=[{"parallel": {"fork": {"one": [first]}}}, *rest])
    lines = [f["value"] for f in _update(new)["facts"] if f["label"] == "Step added setting"]
    assert any(line.startswith("parallel branches: one") for line in lines)


def test_the_fallback_listing_includes_goal_description_and_tests(workflow_world):
    workflow_world({1: _wf_definition()}, missing_base=True)
    new = _wf_definition(
        description="Sends the count",
        tests=[{"name": "posts once"}, {"name": "stays quiet"}],
    )
    facts = _facts(_update(new))
    assert facts["Goal"] == "Report the weekly count"
    assert facts["Description"] == "Sends the count"
    assert "posts once" in facts["Tests"] and "stays quiet" in facts["Tests"]


def test_an_added_step_shows_its_output_schema_and_nested_workflow_digest(workflow_world):
    old = _wf_definition(do=_wf_definition()["do"][:1])
    workflow_world({1: old})
    nested = {"sub": {"workflow": "other", "digest": "sha256:" + "ab" * 32}}
    typed = {"judge": {"agent": "$bindings.reviewer", "output_schema": {"problem": "bool"}}}
    p = _update(_wf_definition(do=[*old["do"], nested, typed]))
    settings = " | ".join(f["value"] for f in p["facts"] if f["label"] == "Step added setting")
    assert "sha256:" + "ab" * 32 in settings and "problem" in settings


def test_an_artifact_edit_card_shows_the_proposed_title_summary_and_keywords(readable):
    args = {
        "artifact_id": "x",
        "base_version": 4,
        "idempotency_key": "k",
        "ops": [{"op": "set_meta", "title": "Q4 revenue review", "summary": "", "keywords": []}],
    }
    long_summary = {**args, "ops": [{"op": "set_meta", "summary": "s" * 2000, "keywords": []}]}
    literal = {**args, "ops": [{"op": "set_meta", "summary": "cleared", "keywords": ["cleared"]}]}

    card = _preview("artifact_edit", args)
    copy = _preview("artifact_edit", {**args, "to": "working_copy"})
    long = _facts(_preview("artifact_edit", long_summary))
    words = _facts(_preview("artifact_edit", literal))

    facts = _facts(card)
    assert facts["New title"] == "Q4 revenue review"
    assert {"Remove summary", "Remove keywords"} <= facts.keys()
    assert not {"New summary", "New keywords"} & facts.keys()
    assert "unsupported" not in facts["Change 1"] and card["refusals"] == []
    assert "Remove keywords" in long and long["New summary"].startswith("sss")
    assert (words["New summary"], words["New keywords"]) == ("cleared", "cleared")
    assert not {"Remove summary", "Remove keywords"} & words.keys()
    assert copy["refusals"] == ["title, summary and keywords change a published version, not a working copy"]
