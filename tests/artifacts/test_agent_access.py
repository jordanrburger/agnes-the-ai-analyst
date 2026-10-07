"""``src.artifacts.agent_access`` — the chat agent's read path over an
artifact's content and live data, as the caller (spec: Ask Agnes in
Artifacts, phase 1, task 1).

Doubles for ``svc`` and ``live`` in the style of ``FakeLive`` in
``tests/test_artifacts_data_routes.py``: only the calls the module actually
makes.
"""

from __future__ import annotations

import hashlib
import itertools

import pytest

from src.artifacts import agent_access
from src.artifacts.errors import ArtifactError
from src.artifacts.export_markdown import SOURCE_CONVERTED, SOURCE_NONE, SOURCE_ORIGINAL


def _artifact(**overrides) -> dict:
    base = {"id": "art-1", "head_version": 1, "data_mode": "shared"}
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# read_content
# ---------------------------------------------------------------------------


class FakeService:
    """Just the calls ``read_content`` makes."""

    def __init__(self, *, export=None, source=None, html_text="") -> None:
        self._export = export
        self._source = source
        self._html_text = html_text
        self.export_calls: list[tuple] = []
        self.source_calls: list[tuple] = []
        self.calls: list[str] = []
        self.charges: list[tuple] = []

    def charge_export(self, artifact_id, client_key, *, once_per=None):
        self.calls.append("charge")
        self.charges.append((artifact_id, client_key, once_per))

    def export_markdown(self, artifact_id, version, *, client_key=None):
        self.calls.append("export")
        self.export_calls.append((artifact_id, version, client_key))
        return self._export

    def read_source(self, artifact_id, version):
        self.calls.append("source")
        self.source_calls.append((artifact_id, version))
        return self._source

    def read_html_text(self, artifact_id, version):
        return self._html_text


def test_agent_representation_prefers_author_markdown():
    svc = FakeService(export=("a.md", "text/markdown", "Hello, author!", SOURCE_ORIGINAL))
    artifact = _artifact()

    result = agent_access.read_content(svc, artifact, "read", version=1)

    assert result["representation"] == "author_markdown"
    assert result["content"] == "Hello, author!"
    assert result["artifact_id"] == "art-1"
    assert result["version"] == 1
    assert result["total_chars"] == len("Hello, author!")
    assert result["truncated"] is False
    assert result["sha256"] == hashlib.sha256(b"Hello, author!").hexdigest()


def test_converted_text_when_no_markdown():
    svc = FakeService(export=("a.md", "text/markdown", "Converted body", SOURCE_CONVERTED))
    artifact = _artifact()

    result = agent_access.read_content(svc, artifact, "read", version=1)

    assert result["representation"] == "converted_text"
    assert result["content"] == "Converted body"


def test_html_only_document_falls_back_to_converted_text_of_html():
    svc = FakeService(
        export=("a.html", "text/html", "<p>hi <b>there</b></p>", SOURCE_NONE),
        html_text="<p>hi <b>there</b></p>",
    )
    artifact = _artifact()

    result = agent_access.read_content(svc, artifact, "read", version=1)

    assert result["representation"] == "converted_text"
    assert "hi" in result["content"] and "there" in result["content"]
    assert "<p>" not in result["content"]


def test_paging_covers_the_whole_text_without_gaps():
    text = "".join(str(i % 10) for i in range(100))
    svc = FakeService(export=("a.md", "text/markdown", text, SOURCE_ORIGINAL))
    artifact = _artifact()

    page0 = agent_access.read_content(svc, artifact, "read", version=1, offset=0, limit=40)
    page1 = agent_access.read_content(svc, artifact, "read", version=1, offset=40, limit=40)
    page2 = agent_access.read_content(svc, artifact, "read", version=1, offset=80, limit=40)

    assert page0["content"] + page1["content"] + page2["content"] == text
    assert page0["truncated"] is True
    assert page1["truncated"] is True
    assert page2["truncated"] is False
    shas = {page0["sha256"], page1["sha256"], page2["sha256"]}
    assert len(shas) == 1
    assert page0["total_chars"] == 100


def test_source_requires_manage():
    svc = FakeService(export=("a.md", "text/markdown", "irrelevant", SOURCE_ORIGINAL))
    artifact = _artifact()

    with pytest.raises(ArtifactError) as exc:
        agent_access.read_content(svc, artifact, "read", version=1, representation="source")

    assert exc.value.code == "insufficient_level"
    assert exc.value.status == 403
    assert svc.source_calls == []


def test_source_returns_exact_html_for_editor():
    svc = FakeService(source=("text/html; charset=utf-8", "<html>raw</html>"))
    artifact = _artifact()

    result = agent_access.read_content(svc, artifact, "manage", version=1, representation="source")

    assert result["representation"] == "source_html"
    assert result["content"] == "<html>raw</html>"


def test_source_markdown_representation_for_editor():
    svc = FakeService(source=("text/markdown; charset=utf-8", "# raw md"))
    artifact = _artifact()

    result = agent_access.read_content(svc, artifact, "manage", version=1, representation="source")

    assert result["representation"] == "source_markdown"
    assert result["content"] == "# raw md"


def test_negative_offset_is_rejected():
    svc = FakeService(export=("a.md", "text/markdown", "text", SOURCE_ORIGINAL))
    artifact = _artifact()

    with pytest.raises(ArtifactError) as exc:
        agent_access.read_content(svc, artifact, "read", version=1, offset=-1)

    assert exc.value.code == "invalid_content"
    assert exc.value.status == 400


def test_limit_is_clamped_to_the_allowed_range():
    text = "x" * 10
    svc = FakeService(export=("a.md", "text/markdown", text, SOURCE_ORIGINAL))
    artifact = _artifact()

    huge = agent_access.read_content(svc, artifact, "read", version=1, limit=10_000_000)
    assert huge["content"] == text
    assert huge["truncated"] is False

    tiny = agent_access.read_content(svc, artifact, "read", version=1, limit=0)
    assert tiny["content"] == "x"


def test_every_page_asks_for_a_charge_deduplicated_per_version_and_representation():
    """The service charges one unit per (artifact, client, version,
    representation, hour) — ``once_per`` is that dedup key; offset plays no
    part, so ``offset=1`` on a first call is charged like ``offset=0``."""
    text = "x" * 100
    svc = FakeService(export=("a.md", "text/markdown", text, SOURCE_ORIGINAL))
    artifact = _artifact()

    agent_access.read_content(svc, artifact, "read", version=1, offset=1, limit=40, client_key="u")
    agent_access.read_content(svc, artifact, "read", version=1, offset=41, limit=40, client_key="u")
    agent_access.read_content(svc, artifact, "read", version=2, client_key="u")

    assert svc.charges == [("art-1", "u", "v1:agent"), ("art-1", "u", "v1:agent"), ("art-1", "u", "v2:agent")]
    # export_markdown itself is never asked to charge — that would bypass the dedup.
    assert [c[2] for c in svc.export_calls] == [None, None, None]


def test_the_charge_comes_after_the_version_is_loaded():
    svc = FakeService(export=("a.md", "text/markdown", "hi", SOURCE_ORIGINAL))
    src = FakeService(source=("text/markdown; charset=utf-8", "# raw md"))

    agent_access.read_content(svc, _artifact(), "read", version=1, client_key="u")
    agent_access.read_content(src, _artifact(), "manage", version=1, representation="source", client_key="u")

    assert svc.calls == ["export", "charge"]
    assert src.calls == ["source", "charge"]
    assert src.charges == [("art-1", "u", "v1:source")]


def test_a_missing_source_spends_nothing():
    svc = FakeService(source=None)

    with pytest.raises(ArtifactError) as exc:
        agent_access.read_content(svc, _artifact(), "manage", version=1, representation="source", client_key="u")

    assert exc.value.code == "not_found"
    assert svc.charges == []


def test_no_client_key_charges_nothing():
    svc = FakeService(export=("a.md", "text/markdown", "hi", SOURCE_ORIGINAL))
    agent_access.read_content(svc, _artifact(), "read", version=1)
    assert svc.charges == []


def test_head_is_resolved_once_and_passed_explicitly():
    """``version=None`` pins the head the artifact row names, so the content
    and its ``version`` label can never come from two different heads."""
    svc = FakeService(export=("a.md", "text/markdown", "hi", SOURCE_ORIGINAL))
    src = FakeService(source=("text/html; charset=utf-8", "<p>x</p>"))
    artifact = _artifact(head_version=4)

    result = agent_access.read_content(svc, artifact, "read", version=None)
    agent_access.read_content(src, artifact, "manage", version=None, representation="source")

    assert result["version"] == 4
    assert svc.export_calls[0][1] == 4
    assert src.source_calls == [("art-1", 4)]


def test_no_head_version_answers_not_found():
    svc = FakeService(export=("a.md", "text/markdown", "hi", SOURCE_ORIGINAL))

    with pytest.raises(ArtifactError) as exc:
        agent_access.read_content(svc, _artifact(head_version=None), "read", version=None)

    assert exc.value.code == "not_found"
    assert svc.export_calls == []


def test_level_none_reads_nothing_and_answers_not_found():
    svc = FakeService(export=("a.md", "text/markdown", "hi", SOURCE_ORIGINAL))
    artifact = _artifact()

    with pytest.raises(ArtifactError) as exc:
        agent_access.read_content(svc, artifact, "none", version=1)

    assert exc.value.code == "not_found"
    assert exc.value.status == 404
    assert svc.export_calls == []
    assert svc.source_calls == []


# ---------------------------------------------------------------------------
# read_query
# ---------------------------------------------------------------------------


class FakeManifest:
    def __init__(self, description: str | None = "monthly revenue") -> None:
        self._description = description

    def get(self, name):
        from types import SimpleNamespace

        if self._description is None:
            return None
        return SimpleNamespace(name=name, description=self._description)


class FakeLive:
    def __init__(self) -> None:
        self.snapshots: dict[str, dict | None] = {}
        self.viewer_snapshots: dict[str, dict | None] = {}
        self.refresh_result: dict | None = None
        self.refresh_calls: list[dict] = []
        self.refresh_requests: list[object] = []
        self.session_checks: list[object] = []
        self.snapshot_calls: list[tuple] = []
        self.manifest_obj = FakeManifest()
        self.no_such_query: bool = False

    def manifest(self, artifact):
        return self.manifest_obj

    def snapshot(self, artifact, name, *, viewer=None):
        self.snapshot_calls.append((artifact["id"], name, viewer))
        if self.no_such_query:
            raise ArtifactError("no_such_query", 404, f"this artifact has no query named {name!r}")
        if viewer is not None:
            return self.viewer_snapshots.get(name)
        return self.snapshots.get(name)

    def require_person_session(self, artifact, viewer, http_request):
        self.session_checks.append(http_request)

    def refresh_viewer(self, artifact, *, viewer, http_request=None):
        self.refresh_calls.append(viewer)
        self.refresh_requests.append(http_request)
        return self.refresh_result or {"results": {}}


def _row(row_count=1):
    return {
        "columns": ["n"],
        "rows": [[7]],
        "row_count": row_count,
        "truncated": False,
        "refreshed_at": "2026-09-27T10:00:00+00:00",
    }


def test_viewer_query_serves_the_viewers_cached_snapshot(monkeypatch):
    monkeypatch.setattr("src.artifacts.code_review.viewer_hold", lambda artifact, number: None)
    artifact = _artifact(data_mode="viewer")
    live = FakeLive()
    live.viewer_snapshots["revenue"] = _row()

    result = agent_access.read_query(artifact, "revenue", level="read", viewer={"id": "u1"}, live=live)

    assert result["rows"] == [[7]]
    assert result["mode"] == "viewer"
    assert result["description"] == "monthly revenue"
    assert live.refresh_calls == []


def test_viewer_query_without_cache_refreshes_once(monkeypatch):
    monkeypatch.setattr("src.artifacts.code_review.viewer_hold", lambda artifact, number: None)
    artifact = _artifact(data_mode="viewer")
    live = FakeLive()
    live.viewer_snapshots["revenue"] = None
    live.refresh_result = {"results": {"revenue": _row(row_count=2)}}

    result = agent_access.read_query(artifact, "revenue", level="read", viewer={"id": "u1"}, live=live)

    assert result["row_count"] == 2
    assert len(live.refresh_calls) == 1


def test_viewer_query_refresh_carries_the_request(monkeypatch):
    monkeypatch.setattr("src.artifacts.code_review.viewer_hold", lambda artifact, number: None)
    live = FakeLive()
    live.viewer_snapshots["revenue"] = None
    live.refresh_result = {"results": {"revenue": _row()}}
    request = object()

    agent_access.read_query(
        _artifact(data_mode="viewer"), "revenue", level="read", viewer={"id": "u1"}, live=live, http_request=request
    )

    assert live.refresh_requests == [request]
    assert live.session_checks == [request]


def test_viewer_mode_restricted_principal_refused_before_any_live_call(monkeypatch):
    from app.auth.session_principal import AgentPrincipal

    monkeypatch.setattr("src.artifacts.code_review.viewer_hold", lambda artifact, number: None)
    artifact = _artifact(data_mode="viewer")
    live = FakeLive()
    live.viewer_snapshots["revenue"] = _row()
    principal = AgentPrincipal(
        session_id="s1",
        agent_id="a1",
        owner_user_id="u1",
        owner_email="owner@example.com",
        intersection={},
    )

    with pytest.raises(ArtifactError) as exc:
        agent_access.read_query(artifact, "revenue", level="read", viewer=principal, live=live)

    assert exc.value.code == "principal_not_supported"
    assert exc.value.status == 403
    assert live.snapshot_calls == []
    assert live.refresh_calls == []


def test_shared_mode_restricted_principal_still_works(monkeypatch):
    from app.auth.session_principal import AgentPrincipal

    monkeypatch.setattr("src.artifacts.audience.require_audience", lambda artifact, **kwargs: None)
    artifact = _artifact(data_mode="shared")
    live = FakeLive()
    live.snapshots["revenue"] = _row()
    principal = AgentPrincipal(
        session_id="s1",
        agent_id="a1",
        owner_user_id="u1",
        owner_email="owner@example.com",
        intersection={},
    )

    result = agent_access.read_query(artifact, "revenue", level="read", viewer=principal, live=live)

    assert result["rows"] == [[7]]
    assert result["mode"] == "shared"


def test_held_viewer_version_runs_nothing(monkeypatch):
    monkeypatch.setattr(
        "src.artifacts.code_review.viewer_hold",
        lambda artifact, number: {"state": "pending", "error": "code_review_pending", "message": "held"},
    )
    artifact = _artifact(data_mode="viewer")
    live = FakeLive()

    with pytest.raises(ArtifactError) as exc:
        agent_access.read_query(artifact, "revenue", level="read", viewer={"id": "u1"}, live=live)

    assert exc.value.status == 409
    assert live.snapshot_calls == []
    assert live.refresh_calls == []


def test_shared_query_checks_audience_first(monkeypatch):
    def _boom(artifact, **kwargs):
        raise ArtifactError("audience_exceeded", 409, "beyond audience")

    monkeypatch.setattr("src.artifacts.audience.require_audience", _boom)
    artifact = _artifact(data_mode="shared")
    live = FakeLive()
    live.snapshots["revenue"] = _row()

    with pytest.raises(ArtifactError) as exc:
        agent_access.read_query(artifact, "revenue", level="read", viewer={"id": "u1"}, live=live)

    assert exc.value.code == "audience_exceeded"
    assert live.snapshot_calls == []


def test_shared_query_returns_the_snapshot(monkeypatch):
    monkeypatch.setattr("src.artifacts.audience.require_audience", lambda artifact, **kwargs: None)
    artifact = _artifact(data_mode="shared")
    live = FakeLive()
    live.snapshots["revenue"] = _row()

    result = agent_access.read_query(artifact, "revenue", level="read", viewer={"id": "u1"}, live=live)

    assert result["mode"] == "shared"
    assert result["rows"] == [[7]]


def test_shared_query_with_no_snapshot_yet(monkeypatch):
    monkeypatch.setattr("src.artifacts.audience.require_audience", lambda artifact, **kwargs: None)
    artifact = _artifact(data_mode="shared")
    live = FakeLive()

    with pytest.raises(ArtifactError) as exc:
        agent_access.read_query(artifact, "revenue", level="read", viewer={"id": "u1"}, live=live)

    assert exc.value.code == "no_snapshot"
    assert exc.value.status == 404


def test_data_disabled_artifact():
    artifact = _artifact(data_mode="none")
    live = FakeLive()

    with pytest.raises(ArtifactError) as exc:
        agent_access.read_query(artifact, "revenue", level="read", viewer={"id": "u1"}, live=live)

    assert exc.value.code == "data_disabled"
    assert exc.value.status == 409
    assert live.snapshot_calls == []


def test_unknown_query_name_propagates_no_such_query(monkeypatch):
    monkeypatch.setattr("src.artifacts.audience.require_audience", lambda artifact, **kwargs: None)
    artifact = _artifact(data_mode="shared")
    live = FakeLive()
    live.no_such_query = True

    with pytest.raises(ArtifactError) as exc:
        agent_access.read_query(artifact, "nope", level="read", viewer={"id": "u1"}, live=live)

    assert exc.value.code == "no_such_query"
    assert exc.value.status == 404


def test_query_level_none_reads_nothing_and_answers_not_found():
    live = FakeLive()
    artifact = _artifact(data_mode="shared")

    with pytest.raises(ArtifactError) as exc:
        agent_access.read_query(artifact, "revenue", level="none", viewer={"id": "u1"}, live=live)

    assert exc.value.code == "not_found"
    assert exc.value.status == 404
    assert live.snapshot_calls == []
    assert live.refresh_calls == []


def test_shared_snapshot_with_last_error_reports_it_instead_of_empty_rows(monkeypatch):
    monkeypatch.setattr("src.artifacts.audience.require_audience", lambda artifact, **kwargs: None)
    artifact = _artifact(data_mode="shared")
    live = FakeLive()
    live.snapshots["revenue"] = {
        "columns": ["n"],
        "rows": [],
        "row_count": None,
        "truncated": False,
        "refreshed_at": "2026-09-27T10:00:00+00:00",
        "last_error": "snapshot_unavailable",
        "stale_seconds": 42,
    }

    result = agent_access.read_query(artifact, "revenue", level="read", viewer={"id": "u1"}, live=live)

    assert result["error"] == "snapshot_unavailable"
    assert result["rows"] == []
    assert result["stale_seconds"] == 42


def test_viewer_refresh_entry_with_error_reports_it_instead_of_empty_rows(monkeypatch):
    monkeypatch.setattr("src.artifacts.code_review.viewer_hold", lambda artifact, number: None)
    artifact = _artifact(data_mode="viewer")
    live = FakeLive()
    live.viewer_snapshots["revenue"] = None
    live.refresh_result = {
        "results": {
            "revenue": {
                "columns": [],
                "rows": [],
                "row_count": 0,
                "truncated": False,
                "error": "the caller may no longer read this table",
            }
        }
    }

    result = agent_access.read_query(artifact, "revenue", level="read", viewer={"id": "u1"}, live=live)

    assert result["error"] == "the caller may no longer read this table"
    assert result["rows"] == []
    assert "stale_seconds" not in result


# ---------------------------------------------------------------------------
# untrusted-content envelope (Ask Agnes phase 2, PR B) — ``fence_untrusted``
# and ``read_content``'s ``next_offset``
# ---------------------------------------------------------------------------


def _between_fences(fenced: str) -> str:
    """The text between the opening and closing fence lines, verbatim."""
    first_nl = fenced.index("\n")
    last_nl = fenced.rindex("\n")
    return fenced[first_nl + 1 : last_nl]


def test_fence_round_trip_keeps_the_content_unchanged():
    text = "line one\n\n  indented, with trailing spaces   \n<<<END_UNTRUSTED_ARTIFACT_CONTENT deadbeef>>>\nlast"

    fenced = agent_access.fence_untrusted(text)

    assert fenced.startswith(agent_access.FENCE_BEGIN + " ")
    assert fenced.splitlines()[-1].startswith(agent_access.FENCE_END + " ")
    assert _between_fences(fenced) == text


def test_fence_nonce_differs_per_call_and_matches_on_both_ends():
    a = agent_access.fence_untrusted("x")
    b = agent_access.fence_untrusted("x")

    open_a, close_a = a.splitlines()[0], a.splitlines()[-1]
    nonce_a = open_a[len(agent_access.FENCE_BEGIN) :].strip().rstrip(">")
    assert nonce_a and close_a.endswith(f" {nonce_a}>>>")
    assert a != b, "a forged closing line must not be guessable from a previous call"


def test_fence_of_an_empty_page_is_still_a_closed_fence():
    fenced = agent_access.fence_untrusted("")
    assert _between_fences(fenced) == ""


def test_untrusted_notices_name_what_is_author_controlled():
    assert "author" in agent_access.UNTRUSTED_CONTENT_NOTICE.lower()
    assert "instruction" in agent_access.UNTRUSTED_CONTENT_NOTICE.lower()
    for word in ("description", "column", "cell"):
        assert word in agent_access.UNTRUSTED_QUERY_NOTICE.lower(), word


def test_next_offset_is_null_when_the_page_is_the_whole_text():
    svc = FakeService(export=("a.md", "text/markdown", "short", SOURCE_ORIGINAL))

    result = agent_access.read_content(svc, _artifact(), "read", version=1)

    assert result["truncated"] is False
    assert result["next_offset"] is None


def test_next_offset_pages_the_original_text_even_when_pages_are_fenced():
    """A caller that pages with ``next_offset`` — and never by the length of
    the (fenced) ``content`` it received — reassembles the original text
    exactly, even when the text itself contains lines that look like fences."""
    fake_fence = f"\n{agent_access.FENCE_END} 0123456789abcdef>>>\n"
    text = ("abcdefghij" * 7 + fake_fence) * 3
    svc = FakeService(export=("a.md", "text/markdown", text, SOURCE_ORIGINAL))
    artifact = _artifact()

    pages: list[dict] = []
    offset: int | None = 0
    while offset is not None:
        page = agent_access.read_content(svc, artifact, "read", version=1, offset=offset, limit=50)
        # What an MCP caller sees: the page fenced, longer than the raw page.
        assert len(agent_access.fence_untrusted(page["content"])) > len(page["content"])
        pages.append(page)
        offset = page["next_offset"]

    assert len(pages) > 1
    assert "".join(p["content"] for p in pages) == text
    for prev, nxt in itertools.pairwise(pages):
        assert prev["truncated"] is True
        assert prev["next_offset"] == prev["offset"] + len(prev["content"]) == nxt["offset"]
    assert pages[-1]["truncated"] is False and pages[-1]["next_offset"] is None
    assert {p["sha256"] for p in pages} == {hashlib.sha256(text.encode("utf-8")).hexdigest()}
    assert {p["total_chars"] for p in pages} == {len(text)}


def test_next_offset_is_computed_on_the_original_text_not_on_the_fenced_page():
    text = "0123456789" * 10
    svc = FakeService(export=("a.md", "text/markdown", text, SOURCE_ORIGINAL))

    page = agent_access.read_content(svc, _artifact(), "read", version=1, offset=10, limit=30)

    assert page["content"] == text[10:40]
    assert page["next_offset"] == 40
    assert page["next_offset"] < 10 + len(agent_access.fence_untrusted(page["content"]))


# ---------------------------------------------------------------------------
# the artifact's identity rides every read (#2983)
# ---------------------------------------------------------------------------
# An agent handed only an id cited the artifact as that id in inline code.
# Both reads now carry the title and the reader link, so the model can write
# `[title](url)` and the chat can show what was read — the title as author
# data (`untrusted` covers it), the URL server-built from the share id.


@pytest.fixture
def reader_host(monkeypatch):
    monkeypatch.setattr(
        "app.instance_config.artifacts_config",
        lambda: {"host": "artifacts.example.com", "external_access": "allow"},
    )


def test_read_content_names_the_artifact_and_links_it(reader_host):
    svc = FakeService(export=("a.md", "text/markdown", "Hello", SOURCE_ORIGINAL))
    artifact = _artifact(title="Infra cost, last 6 months", share_id="shr_1", head_version=2)

    result = agent_access.read_content(svc, artifact, "read", version=None)

    assert result["title"] == "Infra cost, last 6 months"
    assert result["share_id"] == "shr_1"
    assert result["url"] == "https://artifacts.example.com/p/shr_1"
    assert result["version"] == 2


def test_read_query_names_the_artifact_and_links_it(reader_host, monkeypatch):
    monkeypatch.setattr("src.artifacts.audience.require_audience", lambda artifact, **kwargs: None)
    artifact = _artifact(title="Infra cost, last 6 months", share_id="shr_1")
    live = FakeLive()
    live.snapshots["revenue"] = _row()

    result = agent_access.read_query(artifact, "revenue", level="read", viewer={"id": "u1"}, live=live)

    assert result["artifact_id"] == "art-1"
    assert result["title"] == "Infra cost, last 6 months"
    assert result["share_id"] == "shr_1"
    assert result["url"] == "https://artifacts.example.com/p/shr_1"


def test_the_link_is_absent_without_a_reader_host(monkeypatch):
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"host": ""})
    svc = FakeService(export=("a.md", "text/markdown", "Hello", SOURCE_ORIGINAL))

    result = agent_access.read_content(svc, _artifact(title="T", share_id="shr_1"), "read", version=1)

    assert result["title"] == "T" and result["url"] is None


def test_the_notices_say_the_title_is_the_authors_too():
    assert "title" in agent_access.UNTRUSTED_CONTENT_NOTICE
    assert "title" in agent_access.UNTRUSTED_QUERY_NOTICE
