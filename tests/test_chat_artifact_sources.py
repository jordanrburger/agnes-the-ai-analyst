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
    ROLE_QUERIED,
    ROLE_READ,
    ArtifactUse,
    artifact_refs_in_calls,
    artifact_uses,
    attach_artifact_sources,
    conversation_artifacts,
    has_artifact_uses,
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
    assert use == ArtifactUse(ref="art1", role=ROLE_QUERIED, query="infra_cost", refreshed_at="2026-09-28T10:00:00Z")


def test_only_the_agnes_and_kai_host_servers_can_name_an_artifact_tool():
    """Review on PR E: a workspace/marketplace MCP server is attacker-reachable
    and can register a tool called `artifact_read`; stripping ANY
    `mcp__<server>__` prefix let `mcp__evil__artifact_read` count as a
    verified read of whatever `artifact_id` it chose. Only the Agnes stdio
    server (`mcp__agnes__…`, the native runner) and the kai engine's host
    server (`mcp__host__…`, the engine's proven producer) count. A bare name
    has no proven producer, and a dotted name is a proxied universal-MCP
    source (`mcp__agnes__<source>.<tool>`), never a foundation tool."""
    ok = _read_result()
    assert artifact_uses([_tool("mcp__evil__artifact_read", {"artifact_id": "art1"}, ok)]) == []
    assert artifact_uses([_tool("mcp__agnes__src.artifact_read", {"artifact_id": "art1"}, ok)]) == []
    assert artifact_uses([_tool("artifact_read", {"artifact_id": "art1"}, ok)]) == []
    assert artifact_uses([_tool("mcp____artifact_read", {"artifact_id": "art1"}, ok)]) == []
    assert [u.role for u in artifact_uses([_tool("mcp__agnes__artifact_read", {"artifact_id": "art1"}, ok)])] == [
        ROLE_READ
    ]
    assert [u.role for u in artifact_uses([_tool("mcp__host__artifact_read", {"artifact_id": "art1"}, ok)])] == [
        ROLE_READ
    ]
    foundation = _tool("mcp__agnes-foundation__artifact_read", {"artifact_id": "art1"}, ok)
    assert [u.role for u in artifact_uses([foundation])] == [ROLE_READ]
    assert artifact_uses([_tool("mcp__agnes-foundation__src.artifact_read", {"artifact_id": "art1"}, ok)]) == []


def test_a_metadata_read_is_not_a_use():
    """review on #3017: `artifact_get` / `artifact_data` (CLI `show` / `data`)
    read metadata, not content — an answer was not BUILT from them. Sources
    are content reads: `artifact_read`, `artifact_query`, CLI `read`/`query`."""
    meta = json.dumps({"id": "art1", "title": "x", "head_version": 2})
    assert artifact_uses([_tool("mcp__agnes__artifact_get", {"artifact_id": "art1"}, meta)]) == []
    assert artifact_uses([_tool("mcp__agnes__artifact_data", {"artifact_id": "art1"}, meta)]) == []
    assert artifact_uses([_tool("Bash", {"command": "agnes artifact show art1"}, "art1 x")]) == []
    assert artifact_uses([_tool("Bash", {"command": "agnes artifact data art1"}, "q1")]) == []


def test_the_accepted_servers_are_the_approval_seams_constants():
    from app.chat import artifact_sources as mod
    from app.chat.tool_approvals import AGNES_MCP_SERVER, FOUNDATION_MCP_SERVER, HOST_MCP_SERVER

    assert mod._ARTIFACT_TOOL_SERVERS == frozenset({AGNES_MCP_SERVER, FOUNDATION_MCP_SERVER, HOST_MCP_SERVER})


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
    assert artifact_uses(parts) == [ArtifactUse(ref="art1", role=ROLE_QUERIED)]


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
        _tool("Bash", {"command": "cd /w && agnes artifact read art2"}, "Artifact: P (v5)\nUNTRUSTED…"),
        _tool("Bash", {"command": "agnes catalog"}, "35 tables"),
    ]
    assert artifact_uses(parts) == [
        ArtifactUse(ref="shr_1", role=ROLE_READ, version=2),
        ArtifactUse(ref="shr_1", role=ROLE_QUERIED, query="infra_cost", refreshed_at="2026-09-28T10:00:00Z"),
        ArtifactUse(ref="art2", role=ROLE_READ, version=5),
    ]


def test_a_cli_comment_delete_and_a_data_refresh_are_not_uses():
    """review on #3017: classification by subcommand alone recorded
    `comment --thread X --delete` as `commented` and `data --refresh` as a
    read. Flags decide: a delete is neither, a reply is a comment."""
    assert (
        artifact_uses([_tool("Bash", {"command": "agnes artifact comment art1 --thread pct_1 --delete"}, "deleted")])
        == []
    )
    assert artifact_uses([_tool("Bash", {"command": "agnes artifact data art1 --refresh"}, "job j1")]) == []
    assert artifact_uses(
        [_tool("Bash", {"command": "agnes artifact comment art1 --thread pct_1 --body +1"}, "ok")]
    ) == [ArtifactUse(ref="art1", role=ROLE_COMMENTED)]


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


def test_a_cli_read_of_the_html_page_counts_whatever_the_option_order():
    html_first = _tool("Bash", {"command": "agnes artifact read --html shr_1 --version 4"}, "page")
    assert artifact_uses([html_first]) == [ArtifactUse(ref="shr_1", role=ROLE_READ, version=4)]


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
        ArtifactUse(ref="shr_1", role=ROLE_QUERIED, query="q", refreshed_at="2026-09-28T10:00:00Z")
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


def test_a_comment_keeps_the_version_it_was_made_on():
    """review on #3017: a comment on an older version dropped its version.
    The successful result's `version_number` wins; the `version` argument
    is the fallback; and the aggregate reports that version as touched."""
    by_result = _tool(
        "mcp__agnes__artifact_comment",
        {"artifact_id": "art2", "body": "x", "version": 4},
        json.dumps({"id": "pct_1", "version_number": 3}),
    )
    by_arg = _tool(
        "mcp__agnes__artifact_comment", {"artifact_id": "art2", "body": "x", "version": 4}, json.dumps({"id": "pct_2"})
    )
    assert artifact_uses([by_result, by_arg]) == [
        ArtifactUse(ref="art2", role=ROLE_COMMENTED, comment_id="pct_1", version=3),
        ArtifactUse(ref="art2", role=ROLE_COMMENTED, comment_id="pct_2", version=4),
    ]
    (row,) = conversation_artifacts([[by_result]], USER, resolver=_resolver)
    assert row["roles"] == [ROLE_COMMENTED] and row["version"] == 3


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
    # review on #3017: the query chip carries NO content version — a content
    # read of a historical v2 must not label live data v2; queries follow
    # the head's live data.
    assert [(c["ref"], c["query"], c["refreshed_at"], c["version"]) for c in out["claims"]] == [
        ("art1", None, None, 2),
        ("art1", "infra_cost", "2026-09-28T10:00:00Z", None),
    ]


def test_two_reads_of_one_query_keep_the_latest_refresh_time():
    parts = [
        _tool(
            "mcp__agnes__artifact_query",
            {"artifact_id": "art1", "name": "q"},
            _query_result(refreshed_at="2026-09-28T10:00:00Z"),
        ),
        _tool(
            "mcp__agnes__artifact_query",
            {"artifact_id": "art1", "name": "q"},
            _query_result(refreshed_at="2026-09-28T11:00:00Z"),
        ),
        _tool("mcp__agnes__artifact_query", {"artifact_id": "art1", "name": "q"}, _query_result(refreshed_at=None)),
    ]
    out = attach_artifact_sources({"declared": False, "claims": []}, parts, USER, resolver=_resolver)
    assert [c["refreshed_at"] for c in out["claims"] if c["query"]] == ["2026-09-28T11:00:00Z"]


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
    declared one is folded into it rather than shown twice. A declared
    artifact nothing read is kept (with its verdict) only when it resolves
    for the viewer; an unresolvable one is dropped (review on #3017)."""
    sources = {
        "declared": True,
        "claims": [
            {"kind": "table", "ref": "hr", "verified": True},
            {"kind": "artifact", "ref": "shr_1", "verified": True},
            {"kind": "artifact", "ref": "infra cost, last 6 months", "verified": False},
            {"kind": "artifact", "ref": "shr_2", "verified": False},
            {"kind": "artifact", "ref": "something_never_read", "verified": False},
        ],
    }
    parts = [_tool("mcp__agnes__artifact_read", {"artifact_id": "shr_1"}, _read_result())]
    out = attach_artifact_sources(sources, parts, USER, resolver=_resolver)
    assert [(c["kind"], c["ref"], c["verified"]) for c in out["claims"]] == [
        ("table", "hr", True),
        ("artifact", "art2", False),
        ("artifact", "art1", True),
    ]


def test_a_declared_artifact_the_viewer_cannot_resolve_is_dropped():
    """review on #3017: a model-written `artifact: <id>` for an artifact the
    viewer cannot read still showed the model's id/share id as a chip. A
    declared claim that does not resolve for the viewer is dropped; one that
    does is kept with its verdict and gains the title and link."""
    sources = {
        "declared": True,
        "claims": [
            {"kind": "artifact", "ref": "shr_secret", "verified": True},
            {"kind": "artifact", "ref": "shr_2", "verified": False},
            {"kind": "table", "ref": "hr", "verified": True},
        ],
    }
    out = attach_artifact_sources(sources, None, USER, resolver=_resolver)
    assert [(c["kind"], c["ref"], c["verified"]) for c in out["claims"]] == [
        ("artifact", "art2", False),
        ("table", "hr", True),
    ]
    assert out["claims"][0]["title"] == "<img src=x onerror=alert(1)> Proposal"
    assert out["claims"][0]["url"] == "https://a.example.com/p/shr_2"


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
        "head_version": 5,
        "comment_url": "https://a.example.com/p/shr_2/review",
    }
    assert rows[1]["roles"] == [ROLE_READ] and rows[1]["version"] == 2 and rows[1]["comment_url"] is None


@pytest.mark.parametrize("tool", ["mcp__agnes__artifact_update", "mcp__agnes__artifact_update_from_file"])
def test_a_new_version_names_its_number_and_becomes_the_version_touched(tool):
    turns = [
        [
            _tool(
                "mcp__agnes__artifact_read",
                {"artifact_id": "art2", "version": 5},
                _read_result(artifact_id="art2", version=5),
            )
        ],
        [_tool(tool, {"artifact_id": "art2", "base_version": 5}, json.dumps({"number": 6}))],
    ]
    (row,) = conversation_artifacts(turns, USER, resolver=_resolver)
    assert row["roles"] == [ROLE_NEW_VERSION, ROLE_READ]
    assert row["new_version"] == 6 and row["version"] == 6


def test_a_cli_publish_does_not_label_the_write_with_the_head_version():
    turns = [
        [
            _tool(
                "mcp__agnes__artifact_read",
                {"artifact_id": "art2", "version": 4},
                _read_result(artifact_id="art2", version=4),
            )
        ],
        [_tool("Bash", {"command": "agnes artifact update art2 --base-version 4 --file f.md"}, "{}")],
    ]
    (row,) = conversation_artifacts(turns, USER, resolver=_resolver)
    assert row["roles"] == [ROLE_NEW_VERSION, ROLE_READ]
    assert row["new_version"] is None
    assert row["head_version"] == 5
    assert row["version"] == 5


def test_a_cli_publish_keeps_the_read_version_when_the_head_is_pinned_below_it():
    turns = [
        [
            _tool(
                "mcp__agnes__artifact_read",
                {"artifact_id": "art2", "version": 7},
                _read_result(artifact_id="art2", version=7),
            )
        ],
        [_tool("Bash", {"command": "agnes artifact update art2 --base-version 7 --file f.md"}, "{}")],
    ]
    (row,) = conversation_artifacts(turns, USER, resolver=_resolver)
    assert row["new_version"] is None and row["head_version"] == 5 and row["version"] == 7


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
    from app.auth.session_principal import AgentPrincipal

    return AgentPrincipal(
        session_id="cs1",
        agent_id="agent-restricted",
        owner_user_id="u1",
        owner_email="u1@example.com",
        intersection={"artifact": frozenset(artifact_ids)},
    )


def test_a_restricted_principal_sees_only_what_its_intersection_holds(monkeypatch, artifacts_host):
    """Review on PR E: the live frame resolved artifacts as the OWNER and
    went to every sink, so a reader who cannot read artifact
    X still saw its title and link. A restricted session resolves for the
    session's effective principal and a public link never opens for a
    principal."""
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _Repo(_pub(visibility="public")))
    assert resolve_artifact("art1", _principal("art1"))["artifact_id"] == "art1"
    assert resolve_artifact("art1", _principal()) is None
    assert resolve_artifact("shr_cur", _principal()) is None


def test_artifact_sources_for_a_principal_who_cannot_read_are_empty(monkeypatch, artifacts_host):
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


def test_a_reader_link_ref_resolves_to_its_share_id(monkeypatch, artifacts_host):
    """review on #3017: the tools accept a reader link and pass it on as its
    share id, but the persisted args keep the whole URL, which resolved to
    nothing. Refs are parsed with the tools' own helper
    (`src.artifacts.refs.parse_artifact_ref`); a share-id link keeps the
    public-link rule, an `/artifacts/<id>` link is the internal id."""
    from app.chat.artifact_sources import artifact_refs_in_calls

    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _Repo(_pub(visibility="public")))
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, pub: None)
    assert resolve_artifact("https://artifacts.example.com/p/shr_cur", USER)["artifact_id"] == "art1"
    assert resolve_artifact("https://artifacts.example.com/p/shr_cur/review", USER)["artifact_id"] == "art1"
    assert resolve_artifact("https://agnes.example.com/artifacts/art1", USER) is None, "the id never opens a link"
    assert resolve_artifact("https://agnes.example.com/nothing/here", USER) is None
    assert resolve_artifact("not a ref!", USER) is None
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, pub: "read")
    assert resolve_artifact("https://agnes.example.com/artifacts/art1", USER)["artifact_id"] == "art1"
    calls = [{"tool": "mcp__agnes__artifact_read", "args": {"artifact_id": "https://artifacts.example.com/p/shr_cur"}}]
    assert artifact_refs_in_calls(calls) == {"shr_cur"}


def _agent_principal(*artifact_ids: str):
    from app.auth.session_principal import AgentPrincipal

    return AgentPrincipal(
        session_id="as1",
        agent_id="ag1",
        owner_user_id="u1",
        owner_email="u1@example.com",
        intersection={"artifact": frozenset(artifact_ids)},
        caller_user_id="u1",
        caller_email="u1@example.com",
    )


def test_a_scoped_agent_principal_sees_only_its_scope(monkeypatch, artifacts_host):
    """review on #3017 (security): a scoped-agent session's live frame was
    resolved as the OWNER. Every session kind with a narrower principal
    resolves for that principal — an agent whose scope excludes the
    artifact gets no chip and no strip row, whatever its owner may read."""
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _Repo(_pub()))
    parts = [_tool("mcp__agnes__artifact_read", {"artifact_id": "art1"}, _read_result())]
    assert attach_artifact_sources({"declared": False, "claims": []}, parts, _agent_principal())["claims"] == []
    assert conversation_artifacts([parts], _agent_principal(), subject_ref="art1") == []
    assert [
        c["title"]
        for c in attach_artifact_sources({"declared": False, "claims": []}, parts, _agent_principal("art1"))["claims"]
    ] == ["Q3 revenue"]


# ---------------------------------------------------------------------------
# review round 2 on #3017
# ---------------------------------------------------------------------------


def test_a_query_only_turn_cites_the_query_and_not_the_document():
    """review on #3017: a turn that only ran `artifact_query` read rows, not
    the document text — the generic (versionless) document chip claimed a
    content read that never happened. Query-only uses yield only the
    query chip(s); a query that answered with an error yields nothing."""
    only_query = [_tool("mcp__agnes__artifact_query", {"artifact_id": "art1", "name": "revenue"}, _query_result())]
    out = attach_artifact_sources({"declared": False, "claims": []}, only_query, USER, resolver=_resolver)
    assert [(c["ref"], c["query"], c["version"]) for c in out["claims"]] == [("art1", "revenue", None)]
    assert out["claims"][0]["title"] == "Infra cost, last 6 months" and out["claims"][0]["verified"] is True

    errored = [
        _tool("mcp__agnes__artifact_query", {"artifact_id": "art1", "name": "q"}, _query_result(error="boom", rows=[]))
    ]
    out = attach_artifact_sources({"declared": False, "claims": []}, errored, USER, resolver=_resolver)
    assert out["claims"] == []

    cli_query = [_tool("Bash", {"command": "agnes artifact query shr_1 infra_cost --json"}, _query_result())]
    out = attach_artifact_sources({"declared": False, "claims": []}, cli_query, USER, resolver=_resolver)
    assert [(c["ref"], c["query"]) for c in out["claims"]] == [("art1", "infra_cost")]


def test_a_query_read_is_still_read_in_the_strip():
    """The strip's vocabulary is unchanged: a content read and a query read
    are both `read` there — the chip is where the two differ."""
    turns = [[_tool("mcp__agnes__artifact_query", {"artifact_id": "art1", "name": "revenue"}, _query_result())]]
    rows = conversation_artifacts(turns, USER, resolver=_resolver)
    assert [(r["artifact_id"], r["roles"]) for r in rows] == [("art1", [ROLE_READ])]
    both = [
        [
            _tool("mcp__agnes__artifact_read", {"artifact_id": "art1", "version": 2}, _read_result()),
            _tool("mcp__agnes__artifact_query", {"artifact_id": "art1", "name": "revenue"}, _query_result()),
        ]
    ]
    rows = conversation_artifacts(both, USER, resolver=_resolver)
    assert [(r["artifact_id"], r["roles"], r["version"]) for r in rows] == [("art1", [ROLE_READ], 2)]


def test_cli_option_values_are_skipped_by_position_not_by_text():
    """review on #3017: removing an option's value from the positionals by
    string equality dropped the artifact id when the two happened to match
    (`read 2 --version 2` lost the id; `query shr_1 q --limit q` lost the
    query). An option's value is the token AFTER it, by index."""
    read = _tool("Bash", {"command": "agnes artifact read 2 --version 2"}, "Artifact: Two (v2)\nUNTRUSTED…")
    assert artifact_uses([read]) == [ArtifactUse(ref="2", role=ROLE_READ, version=2)]
    read_eq = _tool("Bash", {"command": "agnes artifact read 2 --version=2"}, "Artifact: Two (v2)\nUNTRUSTED…")
    assert artifact_uses([read_eq]) == [ArtifactUse(ref="2", role=ROLE_READ, version=2)]
    query = _tool(
        "Bash", {"command": "agnes artifact query shr_1 q --limit q"}, "m\tv\n1\t2\nas of 2026-09-28T10:00:00Z"
    )
    assert artifact_uses([query]) == [
        ArtifactUse(ref="shr_1", role=ROLE_QUERIED, query="q", refreshed_at="2026-09-28T10:00:00Z")
    ]
    # Options before the positionals, and a flag that takes no value.
    early = _tool("Bash", {"command": "agnes artifact read --version 3 shr_1 --json"}, json.dumps({"version": 3}))
    assert artifact_uses([early]) == [ArtifactUse(ref="shr_1", role=ROLE_READ, version=3)]


def test_cli_read_all_with_max_chars_before_the_id_keeps_the_source():
    whole = _tool(
        "Bash",
        {"command": "agnes artifact read --all --max-chars 900000 shr_1 --version 4"},
        "Artifact: Plan (v4)\nUNTRUSTED…",
    )
    assert artifact_uses([whole]) == [ArtifactUse(ref="shr_1", role=ROLE_READ, version=4)]


def test_the_live_strip_folds_one_fewer_prior_message_than_the_window():
    """review on #3017: the live path folded the newest ARTIFACTS_WINDOW
    prior messages PLUS the new turn (501), while a reload folds the
    newest ARTIFACTS_WINDOW including it — an artifact touched only by the
    oldest prior row was on the live strip and gone after a reload. The
    live path now takes the newest window-minus-one prior messages, from
    one shared constant."""
    from types import SimpleNamespace

    import app.api.chat as chat_api
    from app.chat.artifact_sources import ARTIFACTS_WINDOW, strip_prior_parts

    assert chat_api.ARTIFACTS_WINDOW is ARTIFACTS_WINDOW, "one constant for both paths"
    # newest first, as `list_recent_messages` returns them: message i is
    # assistant when i is even, and carries parts naming its index.
    newest_first = [
        SimpleNamespace(role="assistant" if i % 2 == 0 else "user", parts=[{"i": i}] if i % 2 == 0 else None)
        for i in range(ARTIFACTS_WINDOW + 100)
    ]
    parts = strip_prior_parts(newest_first)
    indexes = [p[0]["i"] for p in parts]
    # Index 0 is the newest message, so oldest-first is DESCENDING here.
    assert indexes == sorted(indexes, reverse=True), "oldest first, as conversation_artifacts expects"
    assert indexes[0] == ARTIFACTS_WINDOW - 2 and indexes[-1] == 0, "the newest window-1 messages only"
    assert len(parts) == ARTIFACTS_WINDOW // 2

    short = newest_first[:5]
    assert [p[0]["i"] for p in strip_prior_parts(short)] == [4, 2, 0]


# ---------------------------------------------------------------------------
# review round 3 on #3017: never raise out of the derivation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "command",
    [
        "agnes artifact",
        "agnes artifact --help",
        "agnes artifact ''",
        "agnes artifact read",
        "agnes artifact --version 2",
        "agnes artifact read --version",
        "agnes artifact query shr_1",
        "cd /w && agnes artifact",
        "agnes artifact \x00 read shr_1",
        "agnes artifact 'unterminated",
    ],
)
def test_a_bare_help_or_garbage_cli_invocation_is_no_use_and_never_raises(command):
    """review on #3017: `agnes artifact` alone (an empty argv) must not
    index into nothing — a parsing bug costs a chip, never the transcript."""
    parts = [_tool("Bash", {"command": command}, "Usage: agnes artifact [OPTIONS] COMMAND [ARGS]...")]
    assert artifact_uses(parts) == []
    assert has_artifact_uses(parts) is False
    assert artifact_refs_in_calls([{"tool": "Bash", "args": {"command": command}}]) == set()


def test_the_derivation_guard_swallows_and_logs_a_failure(caplog):
    """The call sites (live frame, history rows, the verdict's artifact
    refs) wrap the derivation in `derivation_guard`: any exception is one
    warning naming the session, and the caller keeps its default."""
    import logging

    from app.chat.artifact_sources import derivation_guard

    sources = {"declared": False, "claims": [{"kind": "table", "ref": "t"}]}
    with caplog.at_level(logging.WARNING, logger="app.chat.artifact_sources"):
        with derivation_guard("chat-42", "history row"):
            raise IndexError("list index out of range")
        with derivation_guard("chat-42", "strip"):
            sources["claims"].append({"kind": "artifact", "ref": "a"})
    assert sources["claims"][-1]["ref"] == "a", "the guard is transparent when nothing fails"
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1 and "chat-42" in warnings[0].getMessage() and "history row" in warnings[0].getMessage()
    assert warnings[0].exc_info is not None, "the traceback is kept for the operator"


def test_the_derivation_guard_never_swallows_a_cancellation():
    import asyncio

    from app.chat.artifact_sources import derivation_guard

    with pytest.raises(asyncio.CancelledError), derivation_guard("chat-42", "live frame"):
        raise asyncio.CancelledError()


def test_a_cli_query_finds_its_as_of_line_where_the_cli_writes_it():
    """review on #3017: `agnes artifact query` writes the untrusted notice,
    the `Artifact:` header and the `as of` line to STDERR and only the TSV
    to stdout. The native runner's Bash tool hands the model one text with
    both streams, so the line is found in it; a runner that reports the
    streams separately (`{"stdout", "stderr"}`, as a dict or a JSON string)
    is read from both. A read's header is on stdout and is found the same
    way; `--json` bodies are read from stdout only."""
    combined = (
        "m\tv\n1\t2\n"
        "UNTRUSTED CONTENT: the rows below are the artifact author's data.\n"
        "Artifact: Infra cost, last 6 months (v4)\nLink: https://a.example.com/p/shr_1\n"
        "as of 2026-09-28T10:00:00Z\n"
    )
    expected = [ArtifactUse(ref="shr_1", role=ROLE_QUERIED, query="q", refreshed_at="2026-09-28T10:00:00Z")]
    assert artifact_uses([_tool("Bash", {"command": "agnes artifact query shr_1 q"}, combined)]) == expected
    split = {"stdout": "m\tv\n1\t2\n", "stderr": "UNTRUSTED…\nArtifact: X (v4)\nas of 2026-09-28T10:00:00Z\n"}
    assert artifact_uses([_tool("Bash", {"command": "agnes artifact query shr_1 q"}, split)]) == expected
    assert artifact_uses([_tool("Bash", {"command": "agnes artifact query shr_1 q"}, json.dumps(split))]) == expected
    # A read: the header is on stdout; found in a split result too.
    read_split = {"stdout": "Artifact: Infra cost (v4)\nLink: x\nUNTRUSTED…", "stderr": ""}
    assert artifact_uses([_tool("Bash", {"command": "agnes artifact read shr_1"}, read_split)]) == [
        ArtifactUse(ref="shr_1", role=ROLE_READ, version=4)
    ]
    # `--json`: the body is stdout; stderr chatter must not break the parse.
    as_json = {"stdout": json.dumps({"version": 3, "content": "x"}), "stderr": "UNTRUSTED…\n"}
    assert artifact_uses([_tool("Bash", {"command": "agnes artifact read shr_1 --json"}, as_json)]) == [
        ArtifactUse(ref="shr_1", role=ROLE_READ, version=3)
    ]
    q_json = {"stdout": _query_result(), "stderr": "UNTRUSTED…\n"}
    assert artifact_uses([_tool("Bash", {"command": "agnes artifact query shr_1 q --json"}, q_json)]) == [
        ArtifactUse(ref="shr_1", role=ROLE_QUERIED, query="q", refreshed_at="2026-09-28T10:00:00Z")
    ]


def test_declared_artifact_claims_are_never_delivered_raw():
    """Security (review on #3017): a model-written `artifact: X` reaches a
    reader only after the reader-scoped resolution — with NO tool use in
    the turn too. A viewer (a co-drive participant, a scoped agent) who
    cannot open X never sees X, not even its id; a viewer who can gets the
    resolved chip. `drop_artifact_claims` is the fail-closed shape used
    when the resolution cannot run at all."""
    from app.chat.artifact_sources import declares_artifacts, drop_artifact_claims

    declared = {"declared": True, "claims": [{"kind": "artifact", "ref": "art_secret", "verified": False}]}
    assert declares_artifacts(declared) is True
    assert declares_artifacts({"declared": False, "claims": [{"kind": "table", "ref": "t"}]}) is False
    assert declares_artifacts(None) is False

    # No tool use at all: the declared claim is still resolved for the viewer.
    out = attach_artifact_sources(dict(declared, claims=list(declared["claims"])), [], USER, resolver=_resolver)
    assert out["claims"] == [], "art_secret is not the viewer's to see"
    readable = {"declared": True, "claims": [{"kind": "artifact", "ref": "shr_1", "verified": False}]}
    out = attach_artifact_sources(readable, [{"type": "text", "text": "…"}], USER, resolver=_resolver)
    assert [(c["ref"], c["title"], c["verified"]) for c in out["claims"]] == [
        ("art1", "Infra cost, last 6 months", False)
    ]

    # The fail-closed shape: every artifact claim goes, everything else stays.
    mixed = {"declared": True, "claims": [{"kind": "table", "ref": "t"}, {"kind": "artifact", "ref": "art_secret"}]}
    assert drop_artifact_claims(mixed) is mixed and mixed["claims"] == [{"kind": "table", "ref": "t"}]


def _grounded_text(ref: str | None, version: int, *, verified: bool = True) -> str:
    from app.chat.artifact_selection import GroundedSelection, Selection, render_grounded

    grounded = GroundedSelection(
        selection=Selection(exact="grew 12 %"),
        version=version,
        verified=verified,
        occurrences=1 if verified else 0,
        artifact_ref=ref,
    )
    return render_grounded(grounded, "what does this mean?")


def test_a_verified_selection_is_a_document_source_even_when_no_tool_ran():
    out = attach_artifact_sources(
        {"declared": False, "claims": []},
        [{"type": "text", "text": "It means growth."}],
        USER,
        resolver=_resolver,
        user_text=_grounded_text("shr_1", 2),
    )

    assert [(c["ref"], c["title"], c["version"], c["query"]) for c in out["claims"]] == [
        ("art1", "Infra cost, last 6 months", 2, None)
    ]


def test_a_selection_without_a_named_artifact_uses_the_session_subject():
    out = attach_artifact_sources(
        {"declared": False, "claims": []},
        None,
        USER,
        resolver=_resolver,
        user_text=_grounded_text(None, 3),
        subject_ref="shr_1",
    )

    assert [(c["ref"], c["version"]) for c in out["claims"]] == [("art1", 3)]


def test_an_unverified_selection_is_not_a_source():
    out = attach_artifact_sources(
        {"declared": False, "claims": []},
        None,
        USER,
        resolver=_resolver,
        user_text=_grounded_text("shr_1", 2, verified=False),
    )

    assert out["claims"] == []


def test_a_selection_never_overrides_the_version_a_tool_read():
    parts = [_tool("mcp__agnes__artifact_read", {"artifact_id": "shr_1", "version": 3}, _read_result(version=3))]
    out = attach_artifact_sources(
        {"declared": False, "claims": []},
        parts,
        USER,
        resolver=_resolver,
        user_text=_grounded_text("shr_1", 2),
    )

    assert [c["version"] for c in out["claims"]] == [3]


def test_an_earlier_turns_read_is_a_source_of_an_answer_that_names_it():
    prior = [[_tool("mcp__agnes__artifact_read", {"artifact_id": "shr_1", "version": 2}, _read_result())]]
    text = "See [Infra cost, last 6 months](https://a.example.com/p/shr_1) (v2)."
    out = attach_artifact_sources(
        {"declared": False, "claims": []},
        [{"type": "text", "text": text}],
        USER,
        resolver=_resolver,
        prior_parts=prior,
        content=text,
    )

    assert [(c["ref"], c["version"]) for c in out["claims"]] == [("art1", 2)]


def test_an_earlier_turns_read_is_not_a_source_of_an_answer_that_never_names_it():
    prior = [[_tool("mcp__agnes__artifact_read", {"artifact_id": "shr_1", "version": 2}, _read_result())]]
    out = attach_artifact_sources(
        {"declared": False, "claims": []},
        None,
        USER,
        resolver=_resolver,
        prior_parts=prior,
        content="Nothing about any document here.",
    )

    assert out["claims"] == []


def test_an_earlier_turns_query_read_is_a_query_chip_when_the_answer_declares_the_artifact():
    prior = [[_tool("mcp__agnes__artifact_query", {"artifact_id": "shr_1", "name": "infra_cost"}, _query_result())]]
    out = attach_artifact_sources(
        {"declared": True, "claims": [{"kind": "artifact", "ref": "shr_1", "verified": False}]},
        None,
        USER,
        resolver=_resolver,
        prior_parts=prior,
        content="",
    )

    assert [(c["ref"], c["query"]) for c in out["claims"]] == [("art1", "infra_cost")]


def test_the_reload_path_threads_the_selection_and_prior_reads(monkeypatch):
    from types import SimpleNamespace

    from app.api import chat as chat_api

    seen: list[dict] = []

    def fake_attach(sources, parts, user, **kw):
        seen.append({**kw, "prior_uses": list(kw["prior_uses"])})
        return sources

    monkeypatch.setattr(chat_api, "attach_artifact_sources", fake_attach)
    read = [_tool("mcp__agnes__artifact_read", {"artifact_id": "shr_1", "version": 2}, _read_result())]

    def row(i, role, content, parts=None):
        return SimpleNamespace(
            id=str(i),
            role=role,
            content=content,
            tool_calls=None,
            parts=parts,
            sender_email=None,
            created_at=None,
            turn_id=None,
            client_msg_id=None,
            session_id="c1",
        )

    selection_text = _grounded_text("shr_1", 2)
    rows = [
        row(1, "user", selection_text),
        row(2, "assistant", "a", read),
        row(3, "user", "and then?"),
        row(4, "assistant", "b"),
    ]
    chat_api._message_rows(rows, USER, subject_ref="shr_1", stamp_artifacts=False)

    assert seen[0]["user_text"] == selection_text and seen[0]["prior_uses"] == []
    assert seen[1]["user_text"] == "and then?" and [(u.ref, u.version) for u in seen[1]["prior_uses"]] == [("shr_1", 2)]
    assert seen[1]["subject_ref"] == "shr_1" and seen[1]["content"] == "b"


def test_a_wordless_pick_is_not_a_verified_selection():
    from app.chat.artifact_selection import BLOCK_LEAD, grounded_target_of

    wordless = (
        f"{BLOCK_LEAD} — a picked element, no text: what the reader selected in version 2 of the artifact "
        "shr_1 is a chart element and/or bound data, described below.\n\nwhat is this?"
    )
    verified = f"{BLOCK_LEAD} — a picked element, verified: occurs in version 2 of the artifact shr_1.\n\nq"
    assert grounded_target_of(wordless) is None
    assert grounded_target_of(verified) == ("shr_1", 2)


def test_a_prior_read_needs_a_mention_even_when_the_turn_only_queried_the_artifact():
    prior = [[_tool("mcp__agnes__artifact_read", {"artifact_id": "shr_1", "version": 2}, _read_result())]]
    current = [_tool("mcp__agnes__artifact_query", {"artifact_id": "shr_1", "name": "infra_cost"}, _query_result())]
    out = attach_artifact_sources(
        {"declared": False, "claims": []},
        current,
        USER,
        resolver=_resolver,
        prior_parts=prior,
        content="Revenue rose.",
    )

    assert [(c["version"], c["query"]) for c in out["claims"]] == [(None, "infra_cost")]


def test_a_whole_title_a_link_or_an_exact_id_is_a_mention_but_a_fragment_is_not():
    prior = [[_tool("mcp__agnes__artifact_read", {"artifact_id": "shr_1", "version": 2}, _read_result())]]

    def refs(content):
        out = attach_artifact_sources(
            {"declared": False, "claims": []}, None, USER, resolver=_resolver, prior_parts=prior, content=content
        )
        return [(c["ref"], c["version"]) for c in out["claims"]]

    assert refs("Compare the infra cost with last year.") == []
    assert refs("Compare the infra cost, last 6 months with last year.") == [("art1", 2)]
    assert refs("Compare the infra cost, last 6 monthsX with last year.") == []
    assert refs("See shr_10 for details.") == []
    assert refs("See [Infra cost, last 6 months](https://a.example.com/p/other).") == [("art1", 2)]
    assert refs("It is at https://a.example.com/p/shr_1.") == [("art1", 2)]


def test_the_live_turn_selects_the_user_message_of_its_own_turn():
    from types import SimpleNamespace

    from app.chat.manager import _turn_user_text

    def msg(role, content, turn):
        return SimpleNamespace(role=role, content=content, turn_id=turn)

    rows = [msg("user", "later", "t2"), msg("assistant", "a", "t1"), msg("user", "mine", "t1")]
    assert _turn_user_text(rows, "t1") == "mine"
    assert _turn_user_text(rows, "t3") is None
    legacy = [msg("user", "newest", None), msg("user", "older", None)]
    assert _turn_user_text(legacy, "t1") == "newest"


def test_a_title_two_read_artifacts_share_is_not_a_mention_of_either():
    twin = dict(_TITLES["art1"], artifact_id="art9", share_id="shr_9", url="https://a.example.com/p/shr_9")

    def resolver(ref, user):
        if ref in ("art9", "shr_9"):
            return dict(twin)
        return _resolver(ref, user)

    prior = [
        [_tool("mcp__agnes__artifact_read", {"artifact_id": "shr_1", "version": 2}, _read_result())],
        [_tool("mcp__agnes__artifact_read", {"artifact_id": "shr_9", "version": 4}, _read_result())],
    ]

    def refs(content):
        out = attach_artifact_sources(
            {"declared": False, "claims": []}, None, USER, resolver=resolver, prior_parts=prior, content=content
        )
        return sorted(c["ref"] for c in out["claims"])

    assert refs("Infra cost, last 6 months shows a decrease.") == []
    assert refs("See [Infra cost, last 6 months](https://a.example.com/p/shr_9).") == ["art9"]


def test_a_current_read_labels_the_version_even_when_an_earlier_turn_read_a_newer_one():
    prior = [[_tool("mcp__agnes__artifact_read", {"artifact_id": "shr_1", "version": 5}, _read_result())]]
    current = [_tool("mcp__agnes__artifact_read", {"artifact_id": "shr_1", "version": 2}, _read_result())]
    out = attach_artifact_sources(
        {"declared": False, "claims": []}, current, USER, resolver=_resolver, prior_parts=prior, content=""
    )

    assert [(c["ref"], c["version"]) for c in out["claims"]] == [("art1", 2)]


def test_prior_uses_can_be_passed_already_derived():
    from app.chat.artifact_sources import ArtifactUse, ROLE_READ

    out = attach_artifact_sources(
        {"declared": False, "claims": []},
        None,
        USER,
        resolver=_resolver,
        prior_uses=[ArtifactUse(ref="shr_1", role=ROLE_READ, version=2)],
        content="See [Infra cost, last 6 months](https://a.example.com/p/shr_1).",
    )

    assert [(c["ref"], c["version"]) for c in out["claims"]] == [("art1", 2)]


def test_a_delta_fetch_derives_prior_artifact_reads_from_rows_before_the_slice(monkeypatch):
    from datetime import datetime, timedelta
    from types import SimpleNamespace

    from app.chat.message_parts import artifact_read_uses_at_or_before

    read = [_tool("mcp__agnes__artifact_read", {"artifact_id": "shr_1", "version": 2}, _read_result())]
    t0 = datetime(2026, 1, 1)  # noqa: DTZ001

    def row(i, role, parts=None):
        return SimpleNamespace(id=str(i), role=role, parts=parts, created_at=t0 + timedelta(seconds=i))

    newest_first = [row(4, "assistant"), row(3, "user"), row(2, "assistant", read), row(1, "user")]
    assert [(u.ref, u.version) for u in artifact_read_uses_at_or_before("3", newest_first)] == [("shr_1", 2)]
    assert artifact_read_uses_at_or_before("1", newest_first) == []
    assert artifact_read_uses_at_or_before("missing", newest_first) == []


def test_a_legacy_rich_verdict_wording_is_still_a_grounded_target():
    from app.chat.artifact_selection import BLOCK_LEAD, grounded_target_of

    legacy = f"{BLOCK_LEAD} — verified: its text occurs in version 3 of the artifact shr_1.\n\nq"
    legacy_unverified = f"{BLOCK_LEAD} — unverified: its text occurs in version 3 of the artifact shr_1.\n\nq"
    assert grounded_target_of(legacy) == ("shr_1", 3)
    assert grounded_target_of(legacy_unverified) is None


def test_prior_reads_sharing_a_timestamp_keep_transcript_order():
    from datetime import datetime
    from types import SimpleNamespace

    from app.chat.message_parts import artifact_read_uses_at_or_before

    t0 = datetime(2026, 1, 1)  # noqa: DTZ001

    def read(version):
        return [_tool("mcp__agnes__artifact_read", {"artifact_id": "shr_1", "version": version}, _read_result())]

    rows = [
        SimpleNamespace(id="3", role="user", parts=None, created_at=t0),
        SimpleNamespace(id="1", role="assistant", parts=read(1), created_at=t0),
        SimpleNamespace(id="2", role="assistant", parts=read(2), created_at=t0),
    ]
    assert [u.version for u in artifact_read_uses_at_or_before("3", rows)] == [1, 2]


def test_a_declared_claim_resolving_to_a_read_artifact_by_another_name_is_folded_into_the_derived_claim():
    sources = {
        "declared": True,
        "claims": [{"kind": "artifact", "ref": "https://a.example.com/p/shr_1", "verified": True}],
    }
    parts = [_tool("mcp__agnes__artifact_read", {"artifact_id": "shr_1", "version": 2}, _read_result())]
    out = attach_artifact_sources(sources, parts, USER, resolver=lambda ref, user: _resolver("shr_1", user))
    artifact_claims = [c for c in out["claims"] if c["kind"] == "artifact"]
    assert [(c["ref"], c["version"]) for c in artifact_claims] == [("art1", 2)]


def test_a_read_whose_result_names_no_version_stays_unversioned():
    parts = [_tool("mcp__agnes__artifact_read", {"artifact_id": "shr_1"}, "not json")]
    out = attach_artifact_sources({"declared": False, "claims": []}, parts, USER, resolver=_resolver)
    assert [c["version"] for c in out["claims"]] == [None]


@pytest.mark.parametrize("wrap", ["blocks", "content_dict", "structured"])
def test_a_wrapped_mcp_result_is_unwrapped(wrap):
    text = _query_result()
    if wrap == "blocks":
        result = [{"type": "text", "text": text}]
    elif wrap == "content_dict":
        result = {"content": [{"type": "text", "text": text}], "isError": False}
    else:
        result = {"structuredContent": json.loads(text), "content": []}
    parts = [_tool("mcp__agnes__artifact_query", {"artifact_id": "art1", "name": "infra_cost"}, result)]
    (use,) = artifact_uses(parts)
    assert use.refreshed_at == "2026-09-28T10:00:00Z"
    out = attach_artifact_sources({"declared": False, "claims": []}, parts, USER, resolver=_resolver)
    assert out["claims"][0]["refreshed_at"] == "2026-09-28T10:00:00Z"
