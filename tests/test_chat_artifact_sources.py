"""Artifact sources derived from what a turn actually RAN (#2983, Ask Agnes
in Artifacts, PR E).

The model's ```sources block is the model's say-so; an `artifact_read` /
`artifact_query` tool call is the record. `app/chat/artifact_sources.py`
walks a turn's persisted ``parts`` for the artifact tools that succeeded,
resolves each artifact FOR THE CALLER (same access rule as the agent read
routes — an artifact the caller cannot read is never surfaced) and folds
the result into the same `sources` dict the chips are drawn from, as claim
kind ``artifact``. The conversation-level aggregate ("Artifacts in this
conversation") is built from the same uses over every turn.
"""

from __future__ import annotations

import json

import pytest

from app.chat.artifact_sources import (
    ROLE_COMMENTED,
    ROLE_DISCUSSED,
    ROLE_NEW_VERSION,
    ROLE_READ,
    ArtifactUse,
    artifact_uses,
    attach_artifact_sources,
    conversation_artifacts,
    resolve_artifact,
)

# ---------------------------------------------------------------------------
# fixtures: tool parts as the two providers persist them
# ---------------------------------------------------------------------------


def _tool(tool: str, args: dict, result=None, *, is_error: bool = False, state: str | None = None) -> dict:
    part = {"type": "tool", "tool_use_id": f"c-{tool}-{len(json.dumps(args))}", "tool": tool, "args": args}
    if state is not None:
        part["state"] = state
        return part
    if result is None:
        part["state"] = "input-available"
        return part
    part["state"] = "output-error" if is_error else "output-available"
    part["result"] = result
    part["is_error"] = is_error
    return part


def _read_result(**over) -> str:
    body = {"artifact_id": "art1", "version": 2, "representation": "author_markdown", "content": "…"}
    body.update(over)
    return json.dumps(body)


def _query_result(**over) -> str:
    body = {
        "name": "infra_cost",
        "mode": "shared",
        "columns": ["m"],
        "rows": [[1]],
        "refreshed_at": "2026-09-28T10:00:00Z",
    }
    body.update(over)
    return json.dumps(body)


_TITLES = {
    "art1": {
        "artifact_id": "art1",
        "share_id": "shr_1",
        "title": "Infra cost, last 6 months",
        "url": "https://a.example.com/p/shr_1",
        "review_url": "https://a.example.com/p/shr_1/review",
        "head_version": 2,
    },
    "art2": {
        "artifact_id": "art2",
        "share_id": "shr_2",
        "title": "<img src=x onerror=alert(1)> Proposal",
        "url": "https://a.example.com/p/shr_2",
        "review_url": "https://a.example.com/p/shr_2/review",
        "head_version": 5,
    },
}


def _resolver(ref: str, user) -> dict | None:
    for row in _TITLES.values():
        if ref in (row["artifact_id"], row["share_id"]):
            return dict(row)
    return None


USER = {"id": "u1", "email": "u1@example.com"}


# ---------------------------------------------------------------------------
# artifact_uses — pure derivation from parts
# ---------------------------------------------------------------------------


def test_a_native_runner_mcp_read_is_a_read_use():
    parts = [
        {"type": "text", "text": "Reading…"},
        _tool("mcp__agnes__artifact_read", {"artifact_id": "shr_1", "version": 2}, _read_result()),
    ]
    assert artifact_uses(parts) == [ArtifactUse(ref="shr_1", role=ROLE_READ, version=2)]


def test_a_kai_engine_query_carries_the_query_name_and_refresh_time():
    parts = [_tool("mcp__host__artifact_query", {"artifact_id": "art1", "name": "infra_cost"}, _query_result())]
    (use,) = artifact_uses(parts)
    assert use == ArtifactUse(ref="art1", role=ROLE_READ, query="infra_cost", refreshed_at="2026-09-28T10:00:00Z")


def test_only_the_agnes_and_kai_host_servers_can_name_an_artifact_tool():
    """Review on PR E: a workspace/marketplace MCP server is attacker-reachable
    and can register a tool called `artifact_read`; stripping ANY
    `mcp__<server>__` prefix let `mcp__evil__artifact_read` count as a
    verified read of whatever `artifact_id` it chose. Only the Agnes stdio
    server (`mcp__agnes__…`, the native runner) and the kai engine's host
    server (`mcp__host__…`, the engine's proven producer) count. A bare name
    has no proven producer, and a dotted name is a proxied universal-MCP
    source (`mcp__agnes__<source>.<tool>`), never a foundation tool."""
    ok = json.dumps({"id": "art1", "title": "x"})
    assert artifact_uses([_tool("mcp__evil__artifact_read", {"artifact_id": "art1"}, _read_result())]) == []
    assert artifact_uses([_tool("mcp__agnes__src.artifact_read", {"artifact_id": "art1"}, _read_result())]) == []
    assert artifact_uses([_tool("artifact_get", {"artifact_id": "art1"}, ok)]) == []
    assert artifact_uses([_tool("mcp____artifact_get", {"artifact_id": "art1"}, ok)]) == []
    assert [u.role for u in artifact_uses([_tool("mcp__agnes__artifact_get", {"artifact_id": "art1"}, ok)])] == [
        ROLE_READ
    ]
    assert [u.role for u in artifact_uses([_tool("mcp__host__artifact_get", {"artifact_id": "art1"}, ok)])] == [
        ROLE_READ
    ]


def test_the_accepted_servers_are_the_approval_seams_constants():
    from app.chat import artifact_sources as mod
    from app.chat.tool_approvals import AGNES_MCP_SERVER, KAI_HOST_MCP_SERVER

    assert mod._ARTIFACT_TOOL_SERVERS == frozenset({AGNES_MCP_SERVER, KAI_HOST_MCP_SERVER})


def test_a_failed_call_is_not_a_source():
    parts = [
        _tool("mcp__agnes__artifact_read", {"artifact_id": "art9"}, "artifact_not_found", is_error=True),
        _tool("mcp__agnes__artifact_read", {"artifact_id": "art8"}),  # still running / never answered
    ]
    assert artifact_uses(parts) == []


def test_a_query_that_answered_with_an_error_is_a_read_of_the_artifact_but_not_of_the_query():
    parts = [
        _tool("mcp__agnes__artifact_query", {"artifact_id": "art1", "name": "q"}, _query_result(error="boom", rows=[]))
    ]
    assert artifact_uses(parts) == [ArtifactUse(ref="art1", role=ROLE_READ)]


def test_the_version_read_comes_from_the_result_when_the_call_did_not_name_one():
    parts = [_tool("mcp__agnes__artifact_read", {"artifact_id": "art1"}, _read_result(version=4))]
    assert artifact_uses(parts)[0].version == 4


_CLI_READ_STDOUT = (
    "Artifact: Infra cost, last 6 months (v4)\nLink: https://a.example.com/p/shr_1\n"
    'UNTRUSTED CONTENT: …\n<<<UNTRUSTED_ARTIFACT_CONTENT ab>>>\n"version": 7\n<<<END_UNTRUSTED_ARTIFACT_CONTENT ab>>>'
)


def test_the_docker_cli_forms_are_derived_from_the_bash_command():
    parts = [
        _tool("Bash", {"command": "agnes artifact read shr_1 --version 2"}, _CLI_READ_STDOUT),
        _tool("Bash", {"command": "agnes artifact query shr_1 infra_cost --json"}, _query_result()),
        _tool("Bash", {"command": "cd /w && agnes artifact show art2"}, "art2  Proposal"),
        _tool("Bash", {"command": "agnes catalog"}, "35 tables"),
    ]
    assert artifact_uses(parts) == [
        ArtifactUse(ref="shr_1", role=ROLE_READ, version=2),
        ArtifactUse(ref="shr_1", role=ROLE_READ, query="infra_cost", refreshed_at="2026-09-28T10:00:00Z"),
        ArtifactUse(ref="art2", role=ROLE_READ),
    ]


@pytest.mark.parametrize(
    "command",
    [
        "echo agnes artifact read shr_1",
        "true || agnes artifact comment shr_1 --body hi",
        "agnes artifact read shr_1; echo done",
        "agnes artifact read shr_1 | head -c 100",
        "agnes artifact read shr_1 > /tmp/out.txt",
        "agnes artifact read shr_1 2>/dev/null",
        "agnes artifact read shr_1 && agnes artifact read shr_2",
        "agnes artifact read shr_1 &",
        "cat <<'EOF'\nagnes artifact read shr_1\nEOF",
        "# agnes artifact read shr_1",
        "ls && echo agnes artifact read shr_1",
    ],
)
def test_a_cli_invocation_counts_only_alone_at_command_position(command):
    """Review on PR E: `agnes artifact …` anywhere in the token stream counted
    — inside an echo, a heredoc, a comment, or behind `||` on a branch that
    never ran — and its outcome was read off model-controlled stdout. The
    honest rule: exactly ONE invocation, at command position, with nothing
    else on the line that could change what ran or what its status means
    (a leading `cd <dir> &&` is the one tolerated prefix — it prints
    nothing and the invocation still ran only if it succeeded)."""
    assert artifact_uses([_tool("Bash", {"command": command}, _CLI_READ_STDOUT)]) == []


def test_a_cli_write_takes_no_outcome_from_stdout():
    """A version number or a comment id on stdout is whatever the model's
    command printed; a write through the CLI is a role only."""
    parts = [
        _tool(
            "Bash", {"command": "agnes artifact update art2 --base-version 5 --file f.md"}, json.dumps({"number": 99})
        ),
        _tool("Bash", {"command": "agnes artifact comment art1 --body hi"}, json.dumps({"id": "pct_9"})),
    ]
    assert artifact_uses(parts) == [
        ArtifactUse(ref="art2", role=ROLE_NEW_VERSION),
        ArtifactUse(ref="art1", role=ROLE_COMMENTED),
    ]


def test_a_cli_read_takes_its_version_from_the_clis_own_header_only():
    """`agnes artifact read X` without `--version` reads the head; the version
    it read is on the CLI's own `Artifact: <title> (vN)` header line (or in
    the `--json` body), never in the fenced page the author wrote."""
    default = _tool("Bash", {"command": "agnes artifact read shr_1"}, _CLI_READ_STDOUT)
    assert artifact_uses([default]) == [ArtifactUse(ref="shr_1", role=ROLE_READ, version=4)]
    as_json = _tool("Bash", {"command": "agnes artifact read shr_1 --json"}, json.dumps({"version": 3, "content": "x"}))
    assert artifact_uses([as_json]) == [ArtifactUse(ref="shr_1", role=ROLE_READ, version=3)]
    no_header = _tool(
        "Bash", {"command": "agnes artifact read shr_1"}, 'UNTRUSTED\n"version": 7\nArtifact: x (v9) tail'
    )
    assert artifact_uses([no_header]) == [ArtifactUse(ref="shr_1", role=ROLE_READ)]
    stderr_as_of = _tool("Bash", {"command": "agnes artifact query shr_1 q"}, "m\tv\n1\t2\nas of 2026-09-28T10:00:00Z")
    assert artifact_uses([stderr_as_of]) == [
        ArtifactUse(ref="shr_1", role=ROLE_READ, query="q", refreshed_at="2026-09-28T10:00:00Z")
    ]


def test_writes_are_derived_with_their_outcome():
    parts = [
        _tool("mcp__agnes__artifact_comment", {"artifact_id": "art2", "body": "LGTM"}, json.dumps({"id": "pct_1"})),
        _tool(
            "mcp__agnes__artifact_comment_reply",
            {"artifact_id": "art2", "thread_id": "pct_1", "body": "+1"},
            json.dumps({"id": "r1"}),
        ),
        _tool(
            "mcp__agnes__artifact_update",
            {"artifact_id": "art2", "base_version": 5, "markdown": "# v6"},
            json.dumps({"number": 6, "state": "live"}),
        ),
        _tool("Bash", {"command": "agnes artifact comment art1 --body hi"}, "comment pct_2 posted"),
    ]
    assert artifact_uses(parts) == [
        ArtifactUse(ref="art2", role=ROLE_COMMENTED, comment_id="pct_1"),
        ArtifactUse(ref="art2", role=ROLE_COMMENTED, comment_id="r1"),
        ArtifactUse(ref="art2", role=ROLE_NEW_VERSION, version=6),
        ArtifactUse(ref="art1", role=ROLE_COMMENTED),
    ]


def test_an_unrelated_artifact_tool_is_not_a_use():
    parts = [
        _tool("mcp__agnes__artifact_list", {"q": "cost"}, json.dumps({"data": []})),
        _tool("mcp__agnes__artifact_share", {"artifact_id": "art1", "group": "g"}, json.dumps({})),
    ]
    assert artifact_uses(parts) == []


def test_parts_that_are_not_a_list_yield_nothing():
    assert artifact_uses(None) == []
    assert artifact_uses("nope") == []


# ---------------------------------------------------------------------------
# attach_artifact_sources — the claims the chips are drawn from
# ---------------------------------------------------------------------------


def test_a_read_artifact_becomes_a_verified_artifact_claim_with_title_and_link():
    sources = {"declared": False, "claims": []}
    parts = [_tool("mcp__agnes__artifact_read", {"artifact_id": "shr_1", "version": 2}, _read_result())]

    out = attach_artifact_sources(sources, parts, USER, resolver=_resolver)

    assert out is sources
    assert out["claims"] == [
        {
            "kind": "artifact",
            "ref": "art1",
            "verified": True,
            "title": "Infra cost, last 6 months",
            "url": "https://a.example.com/p/shr_1",
            "share_id": "shr_1",
            "version": 2,
            "query": None,
            "refreshed_at": None,
        }
    ]
    assert out["declared"] is False, "the flag still says whether the MODEL declared a block"


def test_a_query_read_adds_a_query_claim_under_the_artifact():
    parts = [
        _tool("mcp__agnes__artifact_read", {"artifact_id": "art1", "version": 2}, _read_result()),
        _tool("mcp__agnes__artifact_query", {"artifact_id": "art1", "name": "infra_cost"}, _query_result()),
    ]
    out = attach_artifact_sources({"declared": False, "claims": []}, parts, USER, resolver=_resolver)
    assert [(c["ref"], c["query"], c["refreshed_at"], c["version"]) for c in out["claims"]] == [
        ("art1", None, None, 2),
        ("art1", "infra_cost", "2026-09-28T10:00:00Z", 2),
    ]


def test_several_calls_on_one_artifact_are_one_claim():
    parts = [
        _tool("mcp__agnes__artifact_read", {"artifact_id": "art1", "offset": 0}, _read_result()),
        _tool("mcp__agnes__artifact_read", {"artifact_id": "shr_1", "offset": 40000}, _read_result()),
        _tool("mcp__agnes__artifact_query", {"artifact_id": "art1", "name": "infra_cost"}, _query_result()),
        _tool("mcp__agnes__artifact_query", {"artifact_id": "shr_1", "name": "infra_cost"}, _query_result()),
    ]
    out = attach_artifact_sources({"declared": False, "claims": []}, parts, USER, resolver=_resolver)
    assert [(c["ref"], c["query"]) for c in out["claims"]] == [("art1", None), ("art1", "infra_cost")]


def test_an_artifact_the_caller_cannot_read_is_not_surfaced():
    parts = [_tool("mcp__agnes__artifact_read", {"artifact_id": "art_secret"}, _read_result(artifact_id="art_secret"))]
    out = attach_artifact_sources({"declared": False, "claims": []}, parts, USER, resolver=_resolver)
    assert out["claims"] == []


def test_a_write_is_not_a_source():
    parts = [_tool("mcp__agnes__artifact_comment", {"artifact_id": "art1", "body": "x"}, json.dumps({"id": "pct"}))]
    out = attach_artifact_sources({"declared": False, "claims": []}, parts, USER, resolver=_resolver)
    assert out["claims"] == []


def test_a_model_declared_artifact_line_naming_a_read_artifact_is_replaced_by_the_derived_claim():
    """The model may write `artifact: shr_1` (or the title, or the id) — the
    derived claim carries strictly more (title, link, version), so the
    declared one is folded into it rather than shown twice."""
    sources = {
        "declared": True,
        "claims": [
            {"kind": "table", "ref": "hr", "verified": True},
            {"kind": "artifact", "ref": "shr_1", "verified": True},
            {"kind": "artifact", "ref": "infra cost, last 6 months", "verified": False},
            {"kind": "artifact", "ref": "something_never_read", "verified": False},
        ],
    }
    parts = [_tool("mcp__agnes__artifact_read", {"artifact_id": "shr_1"}, _read_result())]
    out = attach_artifact_sources(sources, parts, USER, resolver=_resolver)
    assert [(c["kind"], c["ref"]) for c in out["claims"]] == [
        ("table", "hr"),
        ("artifact", "something_never_read"),
        ("artifact", "art1"),
    ]


def test_no_parts_leaves_the_sources_untouched_and_resolves_nothing():
    calls: list[str] = []

    def spy(ref, user):
        calls.append(ref)

    sources = {"declared": True, "claims": [{"kind": "metric", "ref": "m", "verified": True}]}
    assert attach_artifact_sources(sources, None, USER, resolver=spy) == sources
    assert calls == []


def test_the_title_is_carried_as_data_never_escaped_here():
    """Escaping is the renderer's job (textContent); the server hands the
    author's title over verbatim so nothing double-escapes."""
    parts = [_tool("mcp__agnes__artifact_read", {"artifact_id": "art2"}, _read_result(artifact_id="art2"))]
    out = attach_artifact_sources({"declared": False, "claims": []}, parts, USER, resolver=_resolver)
    assert out["claims"][0]["title"] == "<img src=x onerror=alert(1)> Proposal"


# ---------------------------------------------------------------------------
# conversation_artifacts — the whole conversation, one row per artifact
# ---------------------------------------------------------------------------


def test_the_conversation_aggregate_ranks_writes_above_reads_and_dedupes():
    turns = [
        [_tool("mcp__agnes__artifact_read", {"artifact_id": "shr_1", "version": 2}, _read_result())],
        None,  # a user turn / a turn with no parts
        [
            _tool("mcp__agnes__artifact_read", {"artifact_id": "art2"}, _read_result(artifact_id="art2", version=5)),
            _tool("mcp__agnes__artifact_comment", {"artifact_id": "art2", "body": "LGTM"}, json.dumps({"id": "pct_1"})),
        ],
        [_tool("mcp__agnes__artifact_query", {"artifact_id": "art1", "name": "infra_cost"}, _query_result())],
    ]
    rows = conversation_artifacts(turns, USER, resolver=_resolver)
    assert [r["artifact_id"] for r in rows] == ["art2", "art1"], "the commented artifact outranks the merely read one"
    assert rows[0] == {
        "artifact_id": "art2",
        "share_id": "shr_2",
        "title": "<img src=x onerror=alert(1)> Proposal",
        "url": "https://a.example.com/p/shr_2",
        "version": 5,
        "roles": [ROLE_COMMENTED, ROLE_READ],
        "new_version": None,
        "comment_url": "https://a.example.com/p/shr_2/review",
    }
    assert rows[1]["roles"] == [ROLE_READ] and rows[1]["version"] == 2 and rows[1]["comment_url"] is None


def test_a_new_version_names_its_number_and_becomes_the_version_touched():
    turns = [
        [
            _tool(
                "mcp__agnes__artifact_read",
                {"artifact_id": "art2", "version": 5},
                _read_result(artifact_id="art2", version=5),
            )
        ],
        [_tool("mcp__agnes__artifact_update", {"artifact_id": "art2", "base_version": 5}, json.dumps({"number": 6}))],
    ]
    (row,) = conversation_artifacts(turns, USER, resolver=_resolver)
    assert row["roles"] == [ROLE_NEW_VERSION, ROLE_READ]
    assert row["new_version"] == 6 and row["version"] == 6


def test_the_sessions_own_subject_is_listed_as_discussed_even_before_it_is_read():
    rows = conversation_artifacts([], USER, subject_ref="shr_1", resolver=_resolver)
    assert [(r["artifact_id"], r["roles"], r["version"]) for r in rows] == [("art1", [ROLE_DISCUSSED], 2)]


def test_the_subject_keeps_discussed_first_among_its_roles_and_writes_still_rank_first():
    turns = [
        [_tool("mcp__agnes__artifact_read", {"artifact_id": "shr_1"}, _read_result())],
        [_tool("mcp__agnes__artifact_comment", {"artifact_id": "art2", "body": "x"}, json.dumps({"id": "p"}))],
    ]
    rows = conversation_artifacts(turns, USER, subject_ref="shr_1", resolver=_resolver)
    assert [(r["artifact_id"], r["roles"]) for r in rows] == [
        ("art2", [ROLE_COMMENTED]),
        ("art1", [ROLE_DISCUSSED, ROLE_READ]),
    ]


def test_failed_calls_and_unreadable_artifacts_never_reach_the_aggregate():
    turns = [
        [
            _tool("mcp__agnes__artifact_read", {"artifact_id": "art1"}, "boom", is_error=True),
            _tool("mcp__agnes__artifact_read", {"artifact_id": "art_secret"}, _read_result(artifact_id="art_secret")),
        ]
    ]
    assert conversation_artifacts(turns, USER, resolver=_resolver) == []


def test_each_ref_is_resolved_once_per_call():
    calls: list[str] = []

    def counting(ref, user):
        calls.append(ref)
        return _resolver(ref, user)

    turns = [[_tool("mcp__agnes__artifact_read", {"artifact_id": "art1"}, _read_result())] for _ in range(5)]
    conversation_artifacts(turns, USER, resolver=counting)
    assert calls == ["art1"]


# ---------------------------------------------------------------------------
# resolve_artifact — the real resolver, under the agent read rule
# ---------------------------------------------------------------------------


class _Repo:
    def __init__(self, pub):
        self._pub = pub

    def get(self, artifact_id):
        return self._pub if self._pub and self._pub["id"] == artifact_id else None

    def get_by_share_id(self, share_id):
        return self._pub if self._pub and self._pub["share_id"] == share_id else None


def _pub(**over):
    base = {
        "id": "art1",
        "share_id": "shr_cur",
        "title": "Q3 revenue",
        "head_version": 3,
        "visibility": "instance",
        "status": "draft",
    }
    base.update(over)
    return base


@pytest.fixture
def artifacts_host(monkeypatch):
    monkeypatch.setattr(
        "app.instance_config.artifacts_config",
        lambda: {"host": "artifacts.example.com", "external_access": "allow"},
    )


def test_resolve_artifact_for_a_reader(monkeypatch, artifacts_host):
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _Repo(_pub()))
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, pub: "read")
    assert resolve_artifact("shr_cur", USER) == {
        "artifact_id": "art1",
        "share_id": "shr_cur",
        "title": "Q3 revenue",
        "url": "https://artifacts.example.com/p/shr_cur",
        "review_url": "https://artifacts.example.com/p/shr_cur/review",
        "head_version": 3,
    }


def test_resolve_artifact_refuses_what_the_caller_cannot_read(monkeypatch, artifacts_host):
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _Repo(_pub()))
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, pub: None)
    assert resolve_artifact("art1", USER) is None
    assert resolve_artifact("nope", USER) is None


def test_resolve_artifact_never_raises(monkeypatch):
    def boom():
        raise RuntimeError("db down")

    monkeypatch.setattr("src.repositories.artifacts_repo", boom)
    assert resolve_artifact("art1", USER) is None


def test_resolve_artifact_has_no_url_without_a_reader_host(monkeypatch):
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"host": ""})
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _Repo(_pub()))
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, pub: "read")
    got = resolve_artifact("art1", USER)
    assert got is not None and got["url"] is None and got["review_url"] is None


def _principal(*artifact_ids: str):
    from app.auth.session_principal import SessionPrincipal

    return SessionPrincipal(
        session_id="cs1",
        participant_user_ids=["u1", "u2"],
        participant_emails=["u1@example.com", "u2@example.com"],
        intersection={"artifact": frozenset(artifact_ids)},
    )


def test_a_co_session_principal_sees_only_what_its_intersection_holds(monkeypatch, artifacts_host):
    """Review on PR E: the live frame resolved artifacts as the OWNER and
    went to every sink, so a co-drive participant who cannot read artifact
    X still saw its title and link. A co-session resolves for the session's
    effective principal — the participants' grant intersection — and a
    public link never opens for a principal."""
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _Repo(_pub(visibility="public")))
    assert resolve_artifact("art1", _principal("art1"))["artifact_id"] == "art1"
    assert resolve_artifact("art1", _principal()) is None
    assert resolve_artifact("shr_cur", _principal()) is None


def test_artifact_sources_for_a_participant_who_cannot_read_are_empty(monkeypatch, artifacts_host):
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _Repo(_pub()))
    parts = [_tool("mcp__agnes__artifact_read", {"artifact_id": "art1"}, _read_result())]
    cannot = attach_artifact_sources({"declared": False, "claims": []}, parts, _principal())
    can = attach_artifact_sources({"declared": False, "claims": []}, parts, _principal("art1"))
    assert cannot["claims"] == []
    assert [c["title"] for c in can["claims"]] == ["Q3 revenue"]
    assert conversation_artifacts([parts], _principal(), subject_ref="art1") == []


def test_a_shared_resolver_cache_is_used_by_both_derivations():
    """Review on PR E (perf): one cache per request, not one per row."""
    from app.chat.artifact_sources import ArtifactResolver

    calls: list[str] = []

    def counting(ref, user):
        calls.append(ref)
        return _resolver(ref, user)

    cache = ArtifactResolver(USER, counting)
    parts = [_tool("mcp__agnes__artifact_read", {"artifact_id": "art1"}, _read_result())]
    for _ in range(3):
        attach_artifact_sources({"declared": False, "claims": []}, parts, USER, cache=cache)
    conversation_artifacts([parts, parts], USER, cache=cache)
    assert calls == ["art1"]
