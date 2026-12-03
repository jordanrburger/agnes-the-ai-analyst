"""The reader host's ``/data`` routes — wave-2 spec §2.3, §7.

What is under test here is the GATE, not the query engine: which caller gets
data at all, which token is accepted, and what a refresh answers in each
mode. The :class:`LiveDataService` is therefore a double injected through the
route's dependency (``tests/artifacts/test_live_data.py`` is where the real
service's cadence, fencing and failure rules are proven, against Postgres).

The security half is the reason this file is long: a data token is the only
credential a published document carries, so "a token from artifact A cannot
call B", "a token minted before the share generation moved is dead" and "an
anonymous or guest reader never gets one" each get their own test.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from src.artifacts import row_cap
from src.artifacts.errors import ArtifactError
from tests.artifacts import reader_fixtures as _fx

HOST = _fx.HOST
BASE_URL = _fx.BASE_URL
SHARE = "sharE1"
READER = "reader-1"

artifact = _fx.artifact
artifacts_on = _fx.artifacts_on
reader_state = _fx.reader_state


# -- doubles ---------------------------------------------------------------


class FakeLive:
    """Just the nine calls the routes make."""

    def __init__(self) -> None:
        self.mode = "shared"
        self.allowed = True
        self.next_at: datetime | None = None
        self.no_queries = False
        self.snapshots: dict[str, dict] = {
            "revenue": {
                "columns": ["n"],
                "rows": [[1]],
                "row_count": 1,
                "truncated": False,
                "refreshed_at": "2026-09-22T10:00:00+00:00",
                "stale_seconds": 12,
                "generation": 3,
                "last_error": None,
            }
        }
        self.enqueued: list[tuple[str, str | None]] = []
        self.viewer_runs: list[dict] = []
        self.shared_runs: list[str | None] = []
        self.fetches: tuple = ()
        self.cache = None
        self.limits: dict = {"max_result_bytes": 5242880}
        self.on_refresh = None
        self.on_watch = None
        self.viewer_results: dict | None = None
        self.direct_runs: list[dict] = []
        self.direct_charges = 0
        self.charged: list[tuple[int, int]] = []
        self.planned: list | None = None
        self.item_refusal: Exception | None = None
        self.session_refusal: Exception | None = None

    def manifest_for(self, artifact: dict, *, viewer: dict | None = None) -> dict:
        return {
            "mode": self.mode,
            "queries": [{"name": "revenue", "description": "money", "max_rows": 5000}],
            "generation": 3,
            "refresh_min_interval_s": 3600,
            "can_refresh": self.allowed,
            "next_allowed_at": self.next_at.isoformat() if self.next_at else None,
            "viewer_id": (viewer or {}).get("id"),
        }

    def snapshot(self, artifact: dict, name: str, *, viewer: dict | None = None):
        return self.snapshots.get(name)

    def viewer_snapshots(self, artifact: dict, *, viewer: dict, names=None) -> dict:
        return {name: entry for name, entry in self.snapshots.items() if names is None or name in names}

    def refuse_view_as_passthrough(self, artifact: dict, viewer) -> None:
        return None

    def can_refresh(self, artifact: dict, viewer: dict | None = None) -> bool:
        return self.allowed

    def next_allowed_at(self, artifact: dict, viewer: dict | None = None):
        return self.next_at

    def verification_detail(self, artifact, name, user, result_id):
        return None

    def manifest(self, artifact: dict):
        from types import SimpleNamespace

        return SimpleNamespace(queries=[] if self.no_queries else ["revenue"], fetches=self.fetches)

    def require_person_session(self, artifact: dict, viewer, http_request) -> None:
        if self.session_refusal is not None:
            raise self.session_refusal

    def direct_items(self, artifact: dict, viewer, raw):
        from types import SimpleNamespace

        from src.artifacts.compute import ArtifactCompute

        if self.item_refusal is not None:
            raise self.item_refusal
        if self.planned is not None:
            return self.planned
        published = SimpleNamespace(queries=[SimpleNamespace(name=name) for name in self.snapshots])
        return ArtifactCompute(SimpleNamespace(manifest=lambda _: published))._compute_items(artifact, viewer, raw)

    def charge_direct_open(self, artifact: dict, viewer: dict, *, opens: int = 1, variants: int = 0) -> None:
        self.direct_charges += 1
        self.charged.append((opens, variants))

    @staticmethod
    def viewer_query_workers() -> int:
        return 4

    def run_direct(self, artifact, viewer, queries, *, generation, emit, cancelled, room, outcomes=None, **kwargs):
        self.direct_runs.append(viewer)
        for position, query in enumerate(queries):
            room.acquire()
            line = {"name": query.query.name, "generation": generation, "columns": ["n"], "rows": [[7]], "row_count": 1}
            if query.refusal is not None:
                error = {"code": query.refusal.code, "status": query.refusal.status}
                line = {"name": query.query.name, "generation": generation, "item": query.item, "error": error}
            elif outcomes is not None:
                outcomes[position] = "ready"
            emit(json.dumps(line).encode() + b"\n")

    def enqueue_refresh(self, artifact_id: str, actor_user_id: str | None) -> str:
        self.enqueued.append((artifact_id, actor_user_id))
        return "job_1"

    def refresh_shared(self, artifact: dict, *, actor_user_id: str | None) -> dict:
        self.shared_runs.append(actor_user_id)
        return {"generation": 4, "results": {}, "next_allowed_at": None, "refreshed": True}

    def refresh_viewer(self, artifact: dict, *, viewer: dict, http_request=None, watch=None) -> dict:
        self.viewer_runs.append(viewer)
        if "revenue" in self.snapshots:
            self.snapshots["revenue"] = {**self.snapshots["revenue"], "rows": [[7]], "generation": 0}
        if self.on_refresh is not None:
            self.on_refresh()
        if watch is not None and self.on_watch is not None:
            self.on_watch(watch)
        return {
            "generation": 0,
            "results": self.viewer_results
            or {"revenue": {"columns": ["n"], "rows": [[7]], "row_count": 1, "truncated": False}},
            "refreshed_at": "2026-09-22T10:05:00+00:00",
            "next_allowed_at": None,
            "refreshed": True,
        }


class FakeCore:
    def __init__(self, live) -> None:
        self.live = live

    def _compute_run_all(
        self, context, items, *, generation, emit, cancelled, room, stalled=None, outcomes=None, **_kw
    ):
        from src.artifacts.compute import ComputeLine

        self.live.run_direct(
            context.artifact,
            context.user,
            items,
            generation=generation,
            emit=lambda line: emit(ComputeLine(line)),
            cancelled=cancelled,
            room=room,
            stalled=stalled,
            outcomes=outcomes,
        )


def _core_on_the_double(monkeypatch) -> None:
    from src.artifacts.compute import ArtifactCompute

    planned = ArtifactCompute._compute_items

    def items(self, artifact, viewer, raw):
        if hasattr(self._live, "direct_items"):
            return self._live.direct_items(artifact, viewer, raw)
        return planned(self, artifact, viewer, raw)

    monkeypatch.setattr(ArtifactCompute, "_compute_items", items)
    monkeypatch.setattr(
        ArtifactCompute,
        "_compute_charge",
        lambda self, artifact, viewer, *, opens=1, variants=0: self._live.charge_direct_open(
            artifact, viewer, opens=opens, variants=variants
        ),
    )
    monkeypatch.setattr(
        ArtifactCompute,
        "_compute_run_all",
        lambda self, *args, **kwargs: FakeCore(self._live)._compute_run_all(*args, **kwargs),
    )


class FakeJobs:
    def __init__(self, artifact_id: str) -> None:
        self.rows = {
            "job_1": {
                "id": "job_1",
                "kind": "artifacts-refresh",
                "status": "running",
                "error": None,
                "payload": {"artifact_id": artifact_id, "generation": 4},
            },
            # Enqueued as a target of generation 4; the worker committed 5.
            "job_done": {
                "id": "job_done",
                "kind": "artifacts-refresh",
                "status": "completed",
                "error": None,
                "payload": {"artifact_id": artifact_id, "generation": 4, "result": {"generation": 5}},
            },
        }

    def get(self, job_id: str):
        return self.rows.get(job_id)


EVERYONE = "g-everyone"


class FakeUsers:
    def __init__(self) -> None:
        # The fixture's artifact is instance-wide (``everyone``), so the
        # backing account must be allowed to serve Everyone.
        self.audience: list[str] | None = ["g-sales", EVERYONE]
        self.deactivated: set[str] = set()

    def get_by_id(self, user_id: str):
        if user_id in {READER, "svc"}:
            row = {"id": user_id, "email": f"{user_id}@example.com", "is_admin": False, "active": True}
            if user_id in self.deactivated:
                row.update(active=False, deactivated_at="2026-09-22T09:00:00+00:00")
            return row
        return None

    def artifact_audience(self, user_id: str):
        return self.audience


# -- fixtures --------------------------------------------------------------


@pytest.fixture
def live() -> FakeLive:
    return FakeLive()


@pytest.fixture
def users() -> FakeUsers:
    return FakeUsers()


class FakeReview:
    """The viewer-data gate (``src/artifacts/code_review.py::viewer_hold``):
    ``hold`` is what it answers; ``calls`` records the version it was asked
    about. Released (``None``) by default — the gate's own rules are proven
    in ``tests/artifacts/test_code_review.py``."""

    def __init__(self) -> None:
        self.hold: dict | None = None
        self.calls: list = []

    def __call__(self, artifact: dict, number, repo=None):
        self.calls.append(number)
        return self.hold


@pytest.fixture
def review(monkeypatch) -> FakeReview:
    fake = FakeReview()
    monkeypatch.setattr("src.artifacts.code_review.viewer_hold", fake)
    return fake


@pytest.fixture
def data_client(shared_app, artifacts_on, reader_state, live, users, review, tmp_path, monkeypatch) -> TestClient:
    """A reader-host client whose live-data service is the fake above."""
    from app.api import artifacts_reader

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    pub = reader_state["artifact"]
    pub.update(
        visibility="instance",
        instance_audience="everyone",
        data_mode="shared",
        data_identity_user_id="svc",
        refresh_min_interval_s=3600,
        remote_allowed=False,
        share_generation=0,
        status="published",
    )
    monkeypatch.setattr("src.repositories.users_repo", lambda: users)
    monkeypatch.setattr("src.artifacts.audience.everyone_group_id", lambda: EVERYONE)
    # The reader's standing comes from the instance-wide audience, so neither
    # group membership nor a grant row has to exist for this fixture.
    monkeypatch.setattr("app.auth.access._user_group_ids", lambda user_id: set())
    monkeypatch.setattr("src.repositories.jobs_repo", lambda: FakeJobs(pub["id"]), raising=False)
    shared_app.dependency_overrides[artifacts_reader.live_data_dependency] = lambda: live
    _core_on_the_double(monkeypatch)
    try:
        yield TestClient(shared_app, base_url=BASE_URL)
    finally:
        shared_app.dependency_overrides.pop(artifacts_reader.live_data_dependency, None)


def _token(artifact: dict, *, user_id: str | None = READER, **over) -> str:
    """A data token as the page mints it: bound to a live reader session
    (``tests/test_artifacts_credential_boundaries.py`` covers the binding)."""
    import time

    from app.artifacts.reader_auth import mint_data_token

    over.setdefault(
        "binding", {"sb": "cookie", "sms": int(time.time() * 1000) - 1, "sadm": user_id or "", "rsid": "rs-test"}
    )
    return mint_data_token(artifact, user_id=user_id, **over)


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# -- the manifest ----------------------------------------------------------


def test_the_manifest_answers_a_signed_in_reader(data_client, reader_state):
    token = _token(reader_state["artifact"])
    response = data_client.get(f"/p/{SHARE}/data", headers=_auth(token))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["mode"] == "shared"
    assert [q["name"] for q in body["queries"]] == ["revenue"]
    assert body["can_refresh"] is True
    # A data response is never cached: the gate is re-evaluated per request.
    assert response.headers["cache-control"] == "private, no-store"
    assert "sandbox" not in response.headers["content-security-policy"]


def test_a_snapshot_is_served_with_its_freshness(data_client, reader_state):
    token = _token(reader_state["artifact"])
    body = data_client.get(f"/p/{SHARE}/data/revenue", headers=_auth(token)).json()
    assert body["rows"] == [[1]]
    assert body["stale_seconds"] == 12
    assert body["generation"] == 3


def test_an_unknown_query_is_a_404(data_client, reader_state):
    token = _token(reader_state["artifact"])
    response = data_client.get(f"/p/{SHARE}/data/nope", headers=_auth(token))
    assert response.status_code == 404
    assert response.json()["error"] == "no_snapshot"


def test_viewer_mode_without_a_cached_result_asks_for_a_refresh(data_client, reader_state, live):
    live.mode = "viewer"
    live.snapshots = {}
    reader_state["artifact"]["data_mode"] = "viewer"
    token = _token(reader_state["artifact"])
    response = data_client.get(f"/p/{SHARE}/data/revenue", headers=_auth(token))
    assert response.status_code == 409
    assert response.json()["error"] == "refresh_required"


# -- the viewer-data gate (security review + approved author) --------------

_HOLDS = {
    "pending": {"state": "pending", "error": "code_review_pending", "message": "after the check"},
    "flagged": {"state": "flagged", "error": "code_review_flagged", "message": "flagged"},
    "author": {
        "state": "author_not_approved",
        "error": "viewer_data_author_not_approved",
        "message": "the author of this version is not approved for per-reader data",
    },
}


def _viewer(reader_state, live) -> None:
    live.mode = "viewer"
    reader_state["artifact"]["data_mode"] = "viewer"


@pytest.mark.parametrize("hold", ["pending", "flagged", "author"])
def test_a_held_viewer_version_gets_no_rows_and_runs_no_query(data_client, reader_state, live, review, hold):
    _viewer(reader_state, live)
    review.hold = _HOLDS[hold]
    token = _token(reader_state["artifact"], version_number=2)
    snap = data_client.get(f"/p/{SHARE}/data/revenue", headers=_auth(token))
    assert snap.status_code == 409 and snap.json()["error"] == _HOLDS[hold]["error"]
    refresh = data_client.post(f"/p/{SHARE}/data/refresh", headers=_auth(token))
    assert refresh.status_code == 409 and refresh.json()["error"] == _HOLDS[hold]["error"]
    assert live.viewer_runs == []  # refused before any query ran
    manifest = data_client.get(f"/p/{SHARE}/data", headers=_auth(token)).json()
    assert manifest["held"] == _HOLDS[hold]
    assert manifest["can_refresh"] is False
    assert manifest["viewer_id"] is None  # none of this reader's cached state
    # The gate is asked about the version the PAGE was rendered from.
    assert set(review.calls) == {2}


def test_an_approved_viewer_version_serves_rows(data_client, reader_state, live, review):
    _viewer(reader_state, live)
    token = _token(reader_state["artifact"], version_number=1)
    manifest = data_client.get(f"/p/{SHARE}/data", headers=_auth(token)).json()
    assert manifest["held"] is None and manifest["viewer_id"] == READER
    response = data_client.post(f"/p/{SHARE}/data/refresh", headers=_auth(token))
    assert response.status_code == 200 and response.json()["snapshots"]["revenue"]["rows"] == [[7]]


@pytest.mark.parametrize("refusal", ["held", "closed"])
def test_a_viewer_refresh_never_returns_rows_the_snapshot_route_would_refuse(
    data_client, reader_state, live, review, monkeypatch, refusal
):
    _viewer(reader_state, live)
    if refusal == "held":
        live.on_refresh = lambda: setattr(review, "hold", _HOLDS["flagged"])
    else:
        monkeypatch.setattr("src.artifacts.data_approvals.result_closed", lambda *a: True)
    token = _token(reader_state["artifact"], version_number=1)
    response = data_client.post(f"/p/{SHARE}/data/refresh", headers=_auth(token))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["results"] == {} and body["snapshots"] == {} and "[[7]]" not in response.text
    snap = data_client.get(f"/p/{SHARE}/data/revenue", headers=_auth(token))
    assert body["refused"]["revenue"] == {"status": snap.status_code, "body": snap.json()}
    assert response.headers["cache-control"] == "private, no-store"


def test_a_query_over_its_row_cap_is_a_422_alone_and_its_sibling_still_serves(data_client, reader_state, live):
    _viewer(reader_state, live)
    refused = {
        "columns": [],
        "rows": [],
        "row_count": None,
        "truncated": False,
        "refreshed_at": None,
        "generation": 0,
        "last_error": "query 'big' returns more than 5000 rows; live data is never shown in part",
        "error_code": "row_cap_exceeded",
        "hint": row_cap.HINT,
    }
    live.snapshots["big"] = refused
    token = _token(reader_state["artifact"])

    named = data_client.get(f"/p/{SHARE}/data/big", headers=_auth(token))
    assert named.status_code == 422
    assert named.json() == {"error": "row_cap_exceeded", "message": refused["last_error"], "hint": row_cap.HINT}
    body = data_client.post(f"/p/{SHARE}/data/refresh", headers=_auth(token)).json()
    assert body["refused"]["big"] == {"status": 422, "body": named.json()}
    assert "big" not in body["snapshots"] and body["snapshots"]["revenue"]["rows"] == [[7]]


def test_a_viewer_refresh_keeps_the_whole_answer_within_the_size_bound(data_client, reader_state, live):
    _viewer(reader_state, live)
    small = {**live.snapshots["revenue"], "rows": [[1]]}
    medium = {**small, "rows": [[n, "ž"] for n in range(50)], "row_count": 50}
    big = {**small, "rows": [["é" * 50]] * 200, "row_count": 200}
    cap = len(json.dumps(small, separators=(",", ":"))) * 3 + 2000
    wide = {**small, "rows": [], "row_count": 0, "notes": "x" * cap}
    live.snapshots = {"revenue": small, "tiny": small, "medium": medium, "big": big, "wide": wide}
    live.limits = {"max_result_bytes": cap}
    token = _token(reader_state["artifact"])
    response = data_client.post(f"/p/{SHARE}/data/refresh", headers=_auth(token))
    body = response.json()
    assert len(response.content) <= cap
    assert sorted(body["snapshots"]) == ["medium", "revenue", "tiny"] and body["omitted"] == ["big", "wide"]
    assert body["snapshots"]["medium"] == medium and body["snapshots"]["revenue"]["rows"] == [[7]]
    assert body["results"]["revenue"]["row_count"] == 1 and "rows" not in body["results"]["revenue"]
    assert response.text.count('"rows":[[7]]') == 1

    rows = {name: [[name * 40, n] for n in range(count)] for name, count in (("a", 30), ("b", 60))}
    live.viewer_results = {
        name: {"columns": ["v", "n"], "rows": rows[name], "row_count": len(rows[name]), "truncated": False}
        for name in rows
    }
    live.snapshots = {name: {**small, "rows": rows[name], "row_count": len(rows[name])} for name in rows}
    live.limits = {"max_result_bytes": 0}
    unseeded = data_client.post(f"/p/{SHARE}/data/refresh", headers=_auth(token))
    assert unseeded.json()["snapshots"] == {} and unseeded.json()["omitted"] == ["a", "b"]
    for slack in (10, len(json.dumps(small)) // 2):
        live.limits = {"max_result_bytes": len(unseeded.content) + slack}
        seeded = data_client.post(f"/p/{SHARE}/data/refresh", headers=_auth(token))
        assert len(seeded.content) <= len(unseeded.content) + slack
        body = seeded.json()
        for name in rows:
            assert (name in body["snapshots"]) != ("rows" in body["results"][name])
    live.limits = {"max_result_bytes": 10 * len(unseeded.content)}
    generous = data_client.post(f"/p/{SHARE}/data/refresh", headers=_auth(token))
    assert sorted(generous.json()["snapshots"]) == ["a", "b"] and generous.json()["omitted"] == []


def test_shared_mode_never_consults_the_viewer_gate(data_client, reader_state, live, review):
    review.hold = _HOLDS["flagged"]
    token = _token(reader_state["artifact"])
    assert data_client.get(f"/p/{SHARE}/data/revenue", headers=_auth(token)).status_code == 200
    assert data_client.get(f"/p/{SHARE}/data", headers=_auth(token)).json()["held"] is None
    assert review.calls == []


# -- refresh ---------------------------------------------------------------


def test_a_shared_refresh_enqueues_one_job(data_client, reader_state, live):
    token = _token(reader_state["artifact"])
    response = data_client.post(f"/p/{SHARE}/data/refresh", headers=_auth(token))
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["job_id"] == "job_1"
    assert body["generation"] == 3
    # How long the helper keeps following it: the worker's own run ceiling.
    from app.worker.kinds import _artifacts_refresh_lease_ttl_s

    assert body["max_wait_s"] == _artifacts_refresh_lease_ttl_s() > 60
    assert live.enqueued == [("pub_1", READER)]
    assert live.shared_runs == []  # never inline on the request thread


def test_a_shared_refresh_of_an_artifact_with_no_queries_is_refused(data_client, reader_state, live):
    live.no_queries = True
    token = _token(reader_state["artifact"])
    response = data_client.post(f"/p/{SHARE}/data/refresh", headers=_auth(token))
    assert response.status_code == 409, response.text
    assert live.enqueued == []


def test_a_shared_refresh_inside_the_cadence_answers_the_last_snapshot(data_client, reader_state, live):
    live.allowed = False
    live.next_at = datetime.now(UTC) + timedelta(minutes=30)
    token = _token(reader_state["artifact"])
    response = data_client.post(f"/p/{SHARE}/data/refresh", headers=_auth(token))
    assert response.status_code == 200
    body = response.json()
    assert body["refreshed"] is False
    assert body["next_allowed_at"]
    assert live.enqueued == []


def test_a_viewer_refresh_runs_as_the_caller_and_returns_the_rows(data_client, reader_state, live):
    live.mode = "viewer"
    reader_state["artifact"]["data_mode"] = "viewer"
    token = _token(reader_state["artifact"])
    response = data_client.post(f"/p/{SHARE}/data/refresh", headers=_auth(token))
    assert response.status_code == 200, response.text
    assert response.json()["snapshots"]["revenue"]["rows"] == [[7]]
    assert [v["id"] for v in live.viewer_runs] == [READER]


def test_a_refresh_from_the_sandboxed_document_is_accepted(data_client, reader_state, live):
    """``Origin: null`` is what the sandboxed document's own helper sends.
    The data routes read no cookie — the bearer data token is the whole
    authority — so ``null`` is accepted here, and the response carries the
    CORS grant the browser needs to hand the body to the document."""
    token = _token(reader_state["artifact"])
    response = data_client.post(f"/p/{SHARE}/data/refresh", headers={**_auth(token), "Origin": "null"})
    assert response.status_code == 202, response.text
    assert live.enqueued == [("pub_1", READER)]
    assert response.headers["access-control-allow-origin"] == "null"
    assert "access-control-allow-credentials" not in response.headers
    assert "origin" in response.headers["vary"].lower()


@pytest.fixture
def runs(monkeypatch):
    from app.artifacts import viewer_refresh_runs

    monkeypatch.setattr(viewer_refresh_runs, "_ACTIVE", {})
    monkeypatch.setattr(viewer_refresh_runs, "_RUNS", viewer_refresh_runs.OrderedDict())
    monkeypatch.setattr(viewer_refresh_runs, "_EXECUTING", {})
    return viewer_refresh_runs


def _start_run(data_client, token: str) -> str:
    response = data_client.post(f"/p/{SHARE}/data/refresh?progressive=1", headers=_auth(token))
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "running"
    return response.json()["run_id"]


def _ended(runs, run_id: str):
    deadline = time.monotonic() + 5
    while runs._RUNS[run_id].status == "running" and time.monotonic() < deadline:
        time.sleep(0.01)
    return runs._RUNS[run_id]


@pytest.mark.parametrize("stranger", ["another_session", "another_reader"])
def test_a_refresh_run_answers_only_the_page_session_that_started_it(data_client, reader_state, live, runs, stranger):
    _viewer(reader_state, live)
    gate = threading.Event()
    live.on_watch = lambda watch: gate.wait(5)
    run_id = _start_run(data_client, _token(reader_state["artifact"]))
    if stranger == "another_session":
        other = _token(
            reader_state["artifact"],
            binding={"sb": "cookie", "sms": int(time.time() * 1000) - 1, "sadm": READER, "rsid": "rs-other"},
        )
    else:
        other = _token(reader_state["artifact"], user_id="svc")
    refused = data_client.get(f"/p/{SHARE}/data/refresh/{run_id}", headers=_auth(other))
    gate.set()
    assert (refused.status_code, refused.json()["error"]) == (404, "refresh_run_unknown")
    assert "revenue" not in refused.text


@pytest.mark.parametrize("change", ["session_revoked", "version_held"])
def test_a_refresh_run_stops_and_its_poll_is_refused_once_the_reader_loses_access(
    data_client, reader_state, live, review, runs, monkeypatch, change
):
    _viewer(reader_state, live)
    gate = threading.Event()
    seen: dict = {}

    def observe(watch) -> None:
        gate.wait(5)
        seen["proceed"] = watch.proceed()

    live.on_watch = observe
    token = _token(reader_state["artifact"], version_number=1)
    run_id = _start_run(data_client, token)
    if change == "session_revoked":
        monkeypatch.setattr("app.artifacts.reader_auth.reader_session_ended", lambda rsid: True)
    else:
        review.hold = _HOLDS["flagged"]
    poll = data_client.get(f"/p/{SHARE}/data/refresh/{run_id}", headers=_auth(token))
    gate.set()
    run = _ended(runs, run_id)
    expected = (403, "invalid_data_token") if change == "session_revoked" else (409, "code_review_flagged")
    assert (poll.status_code, poll.json()["error"]) == expected
    assert seen == {"proceed": False}
    assert run.status == "stopped" and run.refusal["body"]["error"] == expected[1]


def test_a_refresh_run_stops_once_its_newest_data_token_has_expired(data_client, reader_state, live, runs, monkeypatch):
    _viewer(reader_state, live)
    seen: dict = {}

    def certified_phase(watch) -> None:
        seen["before"] = watch.proceed()
        monkeypatch.setattr(runs, "_wall", lambda: watch.run.token_exp + 1)
        seen["after"] = watch.proceed()

    live.on_watch = certified_phase
    run = _ended(runs, _start_run(data_client, _token(reader_state["artifact"])))
    assert seen == {"before": True, "after": False}
    assert run.refusal["body"]["error"] == "invalid_data_token"


def test_an_abandoned_run_still_running_counts_against_the_readers_limit(
    data_client, reader_state, live, runs, monkeypatch
):
    from types import SimpleNamespace

    _viewer(reader_state, live)
    now = [1000.0]
    monkeypatch.setattr(runs, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(runs, "MAX_ACTIVE_PER_READER", 1)
    gate = threading.Event()
    live.on_watch = lambda watch: gate.wait(5)
    token = _token(reader_state["artifact"])
    first = _start_run(data_client, token)
    now[0] += runs.LEASE_S + 1
    again = data_client.post(f"/p/{SHARE}/data/refresh?progressive=1", headers=_auth(token))
    executing = list(runs._EXECUTING)
    gate.set()
    assert again.status_code == 200 and "run_id" not in again.json()
    assert executing == [first]
    _ended(runs, first)


def test_a_refresh_run_stops_when_group_access_ends_even_inside_the_refresh_cache(
    data_client, reader_state, live, runs, monkeypatch
):
    from src.refresh_auth_cache import refresh_scope

    class Members:
        _memo_backing = object()

        def __init__(self) -> None:
            self.groups = {READER: {"g-sales"}}

        def list_groups_for_user(self, user_id: str) -> list[str]:
            return sorted(self.groups.get(user_id, set()))

    members = Members()

    def group_ids(user_id: str, conn=None) -> set[str]:
        from src import refresh_auth_cache

        return refresh_auth_cache.group_ids(members, user_id)

    monkeypatch.setattr("app.auth.access._user_group_ids", group_ids)
    monkeypatch.setattr("app.artifacts.access.everyone_column_active", lambda artifact: False)
    monkeypatch.setattr(
        reader_state["repo"], "level_for_groups", lambda artifact_id, groups: "read" if "g-sales" in groups else None
    )
    _viewer(reader_state, live)
    seen: dict = {}
    from types import SimpleNamespace

    now = [1000.0]
    monkeypatch.setattr(runs, "time", SimpleNamespace(monotonic=lambda: now[0]))

    def certified_phase(watch) -> None:
        with refresh_scope(watch.ctx.user):
            seen["before"] = watch.proceed()
            members.groups[READER] = set()
            seen["within"] = watch.proceed()
            seen["final"] = watch.confirm()
            seen["later"] = watch.proceed()

    live.on_watch = certified_phase
    run = _ended(runs, _start_run(data_client, _token(reader_state["artifact"])))
    assert seen == {"before": True, "within": True, "final": False, "later": False}
    assert run.status == "stopped" and run.refusal["status"] == 404


def test_a_refresh_run_sees_a_held_version_once_its_recheck_window_has_passed(
    data_client, reader_state, live, review, runs, monkeypatch
):
    from types import SimpleNamespace

    _viewer(reader_state, live)
    now = [1000.0]
    monkeypatch.setattr(runs, "time", SimpleNamespace(monotonic=lambda: now[0]))
    seen: dict = {}

    def certified_phase(watch) -> None:
        seen["before"] = watch.proceed()
        review.hold = _HOLDS["flagged"]
        seen["within"] = watch.proceed()
        now[0] += runs.AUTHORITY_RECHECK_S + 1
        seen["after"] = watch.proceed()

    live.on_watch = certified_phase
    run = _ended(runs, _start_run(data_client, _token(reader_state["artifact"], version_number=1)))
    assert seen == {"before": True, "within": True, "after": False}
    assert run.refusal["body"]["error"] == "code_review_flagged"


def test_signing_out_stops_a_refresh_run_at_its_next_step(data_client, reader_state, live, runs, monkeypatch):
    _viewer(reader_state, live)
    seen: dict = {}

    def certified_phase(watch) -> None:
        seen["before"] = watch.proceed()
        monkeypatch.setattr("app.artifacts.reader_auth.reader_session_ended", lambda rsid: True)
        seen["next"] = watch.proceed()

    live.on_watch = certified_phase
    run = _ended(runs, _start_run(data_client, _token(reader_state["artifact"])))
    assert seen == {"before": True, "next": False}
    assert run.refusal["body"]["error"] == "invalid_data_token"


@pytest.mark.parametrize("path", ["/data", "/data/revenue", "/data/refresh", "/data/jobs/job_1", "/fetch-progress"])
def test_the_data_preflight_from_a_sandboxed_document_is_answered(data_client, path):
    response = data_client.options(
        f"/p/{SHARE}{path}",
        headers={
            "Origin": "null",
            "Access-Control-Request-Method": "POST" if path.endswith("refresh") else "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    assert response.status_code == 204, response.text
    assert response.headers["access-control-allow-origin"] == "null"
    assert "authorization" in response.headers["access-control-allow-headers"]
    marked = "x-agnes-runtime" in response.headers["access-control-allow-headers"]
    assert marked is path.startswith("/data")
    assert set(response.headers["access-control-allow-methods"].replace(" ", "").split(",")) == {"GET", "POST"}
    assert int(response.headers["access-control-max-age"]) > 0
    assert "access-control-allow-credentials" not in response.headers
    assert "origin" in response.headers["vary"].lower()


def test_a_data_read_from_a_sandboxed_document_carries_the_cors_grant(data_client, reader_state):
    token = _token(reader_state["artifact"])
    response = data_client.get(f"/p/{SHARE}/data/revenue", headers={**_auth(token), "Origin": "null"})
    assert response.status_code == 200, response.text
    assert response.headers["access-control-allow-origin"] == "null"


def test_a_disabled_host_grants_no_preflight_to_a_sandboxed_document(data_client, artifacts_on):
    preflight = {"Origin": "null", "Access-Control-Request-Method": "GET"}
    assert data_client.options(f"/p/{SHARE}/data", headers=preflight).status_code == 204

    artifacts_on["enabled"] = False
    refused = data_client.options(f"/p/{SHARE}/data", headers=preflight)
    assert refused.status_code != 204
    assert refused.headers.get("access-control-allow-origin") != "null"
    assert data_client.get(f"/p/{SHARE}/data", headers={"Origin": "null"}).status_code == 404

    artifacts_on["enabled"] = True
    assert data_client.options(f"/p/{SHARE}/data", headers=preflight).status_code == 204


def test_the_null_origin_grant_is_scoped_to_the_data_routes(data_client, shared_app):
    """Everything else keeps the app-wide CORS answer: another reader route,
    a real foreign origin on a data route, and the main origin."""
    preflight = {"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "authorization"}
    comments = data_client.options(f"/p/{SHARE}/comments", headers={**preflight, "Origin": "null"})
    assert comments.headers.get("access-control-allow-origin") != "null"
    foreign = data_client.options(f"/p/{SHARE}/data", headers={**preflight, "Origin": "https://evil.example"})
    assert foreign.headers.get("access-control-allow-origin") not in ("null", "https://evil.example")
    main = TestClient(shared_app, base_url=_fx.MAIN_URL).options(
        f"/p/{SHARE}/data", headers={**preflight, "Origin": "null"}
    )
    assert main.headers.get("access-control-allow-origin") != "null"


def test_a_comment_with_a_null_origin_is_still_refused(data_client, reader_state):
    """The cookie-authenticated writes keep refusing ``Origin: null``."""
    response = data_client.post(
        f"/p/{SHARE}/comments", json={"body": "hi"}, headers={"Origin": "null", "Accept": "application/json"}
    )
    assert response.status_code == 403
    assert response.json()["error"] == "origin_not_allowed"


def test_a_view_as_data_token_reads_but_never_refreshes_the_shared_snapshot(data_client, reader_state, live):
    token = _token(reader_state["artifact"], read_only=True)
    assert data_client.get(f"/p/{SHARE}/data/revenue", headers=_auth(token)).status_code == 200
    assert data_client.get(f"/p/{SHARE}/data", headers=_auth(token)).json()["can_refresh"] is False
    response = data_client.post(f"/p/{SHARE}/data/refresh", headers=_auth(token))
    assert response.status_code == 403
    assert response.json()["error"] == "view_as_read_only"
    assert live.enqueued == []


def test_a_view_as_data_token_computes_the_viewed_as_readers_own_rows(data_client, reader_state, live):
    """In ``viewer`` mode the refresh IS the read (the helper follows a 409
    with it), and it only computes what the viewed-as person sees."""
    live.mode = "viewer"
    reader_state["artifact"]["data_mode"] = "viewer"
    token = _token(reader_state["artifact"], read_only=True)
    response = data_client.post(f"/p/{SHARE}/data/refresh", headers=_auth(token))
    assert response.status_code == 200, response.text
    assert [v["id"] for v in live.viewer_runs] == [READER]


def test_a_public_artifact_serves_data_to_a_signed_in_reader_without_a_grant(data_client, reader_state, live):
    """Public reads for everyone, signed-in included; the data rules then
    apply as usual (here: ``viewer`` mode, rows run as the reader)."""
    pub = reader_state["artifact"]
    pub.update(visibility="public", instance_audience="shared", data_mode="viewer")
    live.mode = "viewer"
    token = _token(pub)
    response = data_client.post(f"/p/{SHARE}/data/refresh", headers=_auth(token))
    assert response.status_code == 200, response.text
    assert [v["id"] for v in live.viewer_runs] == [READER]


def test_without_a_grant_an_instance_only_artifact_stays_closed(data_client, reader_state):
    pub = reader_state["artifact"]
    pub.update(visibility="instance", instance_audience="shared")
    response = data_client.get(f"/p/{SHARE}/data", headers=_auth(_token(pub)))
    assert response.status_code == 404


def test_the_job_status_is_readable_for_this_artifact_only(data_client, reader_state):
    token = _token(reader_state["artifact"])
    assert data_client.get(f"/p/{SHARE}/data/jobs/job_1", headers=_auth(token)).json()["status"] == "running"
    assert data_client.get(f"/p/{SHARE}/data/jobs/job_x", headers=_auth(token)).status_code == 404


def test_a_finished_job_reports_the_generation_it_committed(data_client, reader_state):
    """The enqueue-time generation is only a target; once the worker has
    run, the generation it actually committed (or found current) is the
    answer. A job still running reports the target."""
    token = _token(reader_state["artifact"])
    assert data_client.get(f"/p/{SHARE}/data/jobs/job_done", headers=_auth(token)).json()["generation"] == 5
    assert data_client.get(f"/p/{SHARE}/data/jobs/job_1", headers=_auth(token)).json()["generation"] == 4


# -- the token -------------------------------------------------------------


@pytest.mark.parametrize("path", ["/data", "/data/revenue"])
def test_no_token_is_sign_in_required(data_client, path):
    response = data_client.get(f"/p/{SHARE}{path}")
    assert response.status_code == 403
    assert response.json()["error"] == "sign_in_required"


def test_a_token_without_an_identity_is_refused(data_client, reader_state):
    """A public reader's or a guest's document carries no identity, so even a
    well-formed token from it never reaches the catalog."""
    token = _token(reader_state["artifact"], user_id=None)
    response = data_client.get(f"/p/{SHARE}/data", headers=_auth(token))
    assert response.status_code == 403
    assert response.json()["error"] == "sign_in_required"


def test_a_token_minted_for_another_artifact_is_refused(data_client, reader_state):
    other = dict(reader_state["artifact"], id="pub_other", share_id="othR")
    response = data_client.get(f"/p/{SHARE}/data", headers=_auth(_token(other)))
    assert response.status_code == 403
    assert response.json()["error"] == "invalid_data_token"


def test_a_token_from_before_the_share_generation_moved_is_dead(data_client, reader_state):
    token = _token(reader_state["artifact"])
    reader_state["artifact"]["share_generation"] = 1
    response = data_client.get(f"/p/{SHARE}/data", headers=_auth(token))
    assert response.status_code == 403
    assert response.json()["error"] == "invalid_data_token"


def test_an_expired_token_is_refused(data_client, reader_state):
    token = _token(reader_state["artifact"], ttl_s=-10)
    response = data_client.get(f"/p/{SHARE}/data", headers=_auth(token))
    assert response.status_code == 403
    assert response.json()["error"] == "invalid_data_token"


def test_a_session_cookie_token_is_not_a_data_token(data_client, reader_state):
    from app.auth.jwt import create_access_token

    session = create_access_token(READER, "r@example.com")
    response = data_client.get(f"/p/{SHARE}/data", headers=_auth(session))
    assert response.status_code == 403
    assert response.json()["error"] == "invalid_data_token"


def test_a_trashed_artifact_answers_404(data_client, reader_state):
    token = _token(reader_state["artifact"])
    reader_state["artifact"]["status"] = "trashed"
    assert data_client.get(f"/p/{SHARE}/data", headers=_auth(token)).status_code == 404


def test_an_instance_wide_artifact_needs_an_account_that_may_serve_everyone(data_client, reader_state, users):
    """``instance``/``everyone`` hands the data to every signed-in account
    without writing a single grant — it still counts against the audience."""
    users.audience = ["g-sales"]
    token = _token(reader_state["artifact"])
    response = data_client.get(f"/p/{SHARE}/data", headers=_auth(token))
    assert response.status_code == 403
    assert response.json()["error"] == "audience_exceeded"


def test_a_deactivated_reader_token_is_refused(data_client, reader_state, users):
    token = _token(reader_state["artifact"])
    users.deactivated.add(READER)
    response = data_client.get(f"/p/{SHARE}/data", headers=_auth(token))
    assert response.status_code == 403
    assert response.json()["error"] == "sign_in_required"


def test_a_token_from_before_the_query_set_changed_is_dead(data_client, reader_state):
    head = reader_state["repo"].get_version("pub_1", 1)
    head["queries_hash"] = "h-new"
    stale = _token(reader_state["artifact"], queries_hash="h-old")
    response = data_client.get(f"/p/{SHARE}/data", headers=_auth(stale))
    assert response.status_code == 403
    assert response.json()["error"] == "invalid_data_token"
    fresh = _token(reader_state["artifact"], queries_hash="h-new")
    assert data_client.get(f"/p/{SHARE}/data", headers=_auth(fresh)).status_code == 200


def test_an_account_with_no_artifact_audience_cannot_back_data(data_client, reader_state, users):
    users.audience = None
    token = _token(reader_state["artifact"])
    response = data_client.get(f"/p/{SHARE}/data", headers=_auth(token))
    assert response.status_code == 403
    assert response.json()["error"] == "audience_exceeded"


# -- the helper tag on the document ---------------------------------------


def test_an_anonymous_reader_gets_the_document_but_no_token(data_client, reader_state):
    body = data_client.get(f"/p/{SHARE}").text
    assert "agnes-artifact.js" not in body


def test_an_artifact_without_live_data_injects_nothing(data_client, reader_state, monkeypatch):
    from app.artifacts import reader_auth

    monkeypatch.setattr(reader_auth, "_viewer_user", lambda request, host: {"id": READER})
    reader_state["artifact"]["data_mode"] = "none"
    assert "agnes-artifact.js" not in data_client.get(f"/p/{SHARE}").text


def test_the_helper_is_served_from_the_static_allowlist(data_client):
    response = data_client.get("/_static/agnes-artifact.js")
    assert response.status_code == 200
    assert "Agnes.data" in response.text or "data:" in response.text


def test_the_component_kit_is_served_with_the_static_headers(data_client):
    response = data_client.get("/_static/agnes-components.js")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/javascript")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-cache"


def test_context_documents_the_live_data_surface(data_client):
    body = data_client.get("/context").json()
    section = body["live_data"]
    assert "/p/{share_id}/data" in section["routes"]
    assert section["helper"] == "/_static/agnes-artifact.js"
    assert set(section["modes"]) == {"none", "shared", "viewer"}
    assert "sign" in section["sign_in_rule"].lower()


# -- the author-published public snapshot (spec section 2.1) ----------------


def _publish_snapshot(reader_state, **over) -> dict:
    pub = reader_state["artifact"]
    pub.update(visibility="public", public_snapshot_allowed=True, password_hash=None)
    pub.update(over)
    return pub


@pytest.mark.parametrize("path", ["/data", "/data/revenue"])
def test_a_published_public_snapshot_is_readable_without_a_token(data_client, reader_state, path):
    _publish_snapshot(reader_state)
    response = data_client.get(f"/p/{SHARE}{path}")
    assert response.status_code == 200, response.text
    if path == "/data":
        # A public-snapshot reader reads; it never refreshes.
        assert response.json()["can_refresh"] is False
    else:
        assert response.json()["rows"] == [[1]]


def test_a_public_snapshot_never_refreshes(data_client, reader_state, live):
    _publish_snapshot(reader_state)
    response = data_client.post(f"/p/{SHARE}/data/refresh")
    assert response.status_code == 403
    assert live.enqueued == []


@pytest.mark.parametrize(
    "over",
    [
        {"public_snapshot_allowed": False},
        {"visibility": "instance"},
        {"data_mode": "viewer"},
        {"password_hash": "x"},
    ],
)
def test_the_public_snapshot_needs_every_condition(data_client, reader_state, over):
    _publish_snapshot(reader_state, **over)
    response = data_client.get(f"/p/{SHARE}/data/revenue")
    assert response.status_code == 403
    assert response.json()["error"] == "sign_in_required"


def test_a_bad_token_does_not_fall_back_to_the_public_snapshot(data_client, reader_state):
    _publish_snapshot(reader_state)
    response = data_client.get(f"/p/{SHARE}/data/revenue", headers=_auth("not-a-token"))
    assert response.status_code == 403
    assert response.json()["error"] == "invalid_data_token"


def test_an_anonymous_reader_of_a_published_snapshot_gets_a_tokenless_helper(data_client, reader_state):
    _publish_snapshot(reader_state)
    body = data_client.get(f"/p/{SHARE}").text
    assert 'src="/_static/agnes-artifact.js"' in body
    assert 'data-token="' not in body
    assert 'data-public-snapshot="1"' in body


# -- renewing the data token -------------------------------------------------
#
# A dashboard left open outlives the 15-minute token. ``POST …/data/token``
# trades a STILL-VALID token for a fresh one, re-answering "may this reader
# have data here?" exactly as a page render would -- never extending a token
# whose grounds are gone, and never resurrecting an expired one.

RENEW = f"/p/{SHARE}/data/token"


def _claims(token: str) -> dict:
    from src.artifacts.secrets import read_data_token

    claims = read_data_token(token)
    assert claims is not None
    return claims


def test_a_valid_token_is_renewed_with_the_same_binding(data_client, reader_state):
    token = _token(reader_state["artifact"], version_number=1, read_only=True)
    response = data_client.post(RENEW, headers={**_auth(token), "Origin": "null"})
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["access-control-allow-origin"] == "null"
    body = response.json()
    assert 0 < body["expires_in"] <= 15 * 60
    fresh = body["token"]
    assert fresh != token
    old, new = _claims(token), _claims(fresh)
    for claim in ("sub", "art", "ver", "qh", "gen", "bnd", "vas"):
        assert new.get(claim) == old.get(claim), claim
    assert new["exp"] >= old["exp"]
    # The new token is a working credential.
    assert data_client.get(f"/p/{SHARE}/data", headers=_auth(fresh)).status_code == 200


def test_renewal_never_outlives_the_reader_session(data_client, reader_state):
    import time

    session_exp = int(time.time()) + 120
    binding = {"sb": "cookie", "sms": int(time.time() * 1000) - 1, "sadm": READER, "rsid": "rs-t", "sexp": session_exp}
    token = _token(reader_state["artifact"], binding=binding)
    body = data_client.post(RENEW, headers=_auth(token)).json()
    assert body["expires_in"] <= 120
    assert _claims(body["token"])["exp"] <= session_exp


def test_an_expired_token_is_not_renewed(data_client, reader_state):
    token = _token(reader_state["artifact"], ttl_s=-10)
    response = data_client.post(RENEW, headers=_auth(token))
    assert response.status_code == 403
    assert response.json()["error"] == "invalid_data_token"


def test_no_token_is_not_renewed(data_client):
    response = data_client.post(RENEW)
    assert response.status_code == 403
    assert response.json()["error"] == "sign_in_required"


def test_a_trashed_artifact_refuses_renewal(data_client, reader_state):
    token = _token(reader_state["artifact"])
    reader_state["artifact"]["status"] = "trashed"
    assert data_client.post(RENEW, headers=_auth(token)).status_code == 404


def test_revoked_access_refuses_renewal(data_client, reader_state):
    token = _token(reader_state["artifact"])
    reader_state["artifact"]["instance_audience"] = "shared"  # no grant for READER
    assert data_client.post(RENEW, headers=_auth(token)).status_code == 404


def test_a_visibility_change_refuses_renewal(data_client, reader_state):
    """A visibility change bumps ``share_generation`` (service); the token
    minted under the old reach is not renewed."""
    token = _token(reader_state["artifact"])
    reader_state["artifact"].update(visibility="public", share_generation=1)
    response = data_client.post(RENEW, headers=_auth(token))
    assert response.status_code == 403
    assert response.json()["error"] == "invalid_data_token"


def test_a_password_set_since_the_page_loaded_refuses_renewal(data_client, reader_state):
    """Setting a password does not move ``share_generation``, only the
    password epoch; a renewal must still not carry a reader past a lock the
    page render would now put in front of them."""
    pub = reader_state["artifact"]
    pub.update(visibility="public")
    token = _token(pub)
    pub.update(password_hash="x", password_epoch=1)
    response = data_client.post(RENEW, headers=_auth(token))
    assert response.status_code == 403
    assert response.json()["error"] == "password_required"


def test_a_password_set_since_the_page_loaded_stops_data_calls(data_client, reader_state):
    pub = reader_state["artifact"]
    pub.update(visibility="public")
    token = _token(pub)
    pub.update(password_hash="x", password_epoch=1)
    for method, path in (("GET", "/data"), ("GET", "/data/revenue"), ("POST", "/data/refresh")):
        response = data_client.request(method, f"/p/{SHARE}{path}", headers=_auth(token))
        assert response.status_code == 403, path
        assert response.json()["error"] == "password_required"
    assert data_client.get(f"/p/{SHARE}/data", headers=_auth(_token(pub))).status_code == 200
    pub["owner_user_id"] = READER
    assert data_client.get(f"/p/{SHARE}/data", headers=_auth(token)).status_code == 200


def test_a_token_minted_after_unlocking_is_renewed(data_client, reader_state):
    pub = reader_state["artifact"]
    pub.update(visibility="public", password_hash="x", password_epoch=2)
    token = _token(pub)
    assert data_client.post(RENEW, headers=_auth(token)).status_code == 200


def test_a_view_as_token_is_renewed_read_only(data_client, reader_state):
    """Renewal is a POST, but it is not a refresh: a view-as token on a
    ``shared`` artifact renews (still read-only) instead of being refused."""
    token = _token(reader_state["artifact"], read_only=True)
    response = data_client.post(RENEW, headers=_auth(token))
    assert response.status_code == 200, response.text
    fresh = response.json()["token"]
    assert _claims(fresh).get("vas") is True
    assert data_client.post(f"/p/{SHARE}/data/refresh", headers=_auth(fresh)).status_code == 403


def test_the_document_tag_says_how_long_its_token_lives(data_client, reader_state, monkeypatch, users):
    from app.artifacts import reader_auth
    from src.artifacts.secrets import mint_viewer_cookie

    monkeypatch.setattr(reader_auth, "_viewer_user", lambda request, host: {"id": READER})
    data_client.cookies.set("__Host-" + reader_auth.VIEWER_COOKIE, mint_viewer_cookie(READER, HOST), domain=HOST)
    body = data_client.get(f"/p/{SHARE}").text
    import re

    match = re.search(r'data-token-ttl="(\d+)"', body)
    assert match is not None
    assert 0 < int(match.group(1)) <= 15 * 60
    starter, helper = re.findall(r'data-token="([^"]+)"', body)
    assert starter == helper
    assert body.index("__agnesDataStart") < body.index("<body>") < body.index('src="/_static/agnes-artifact.js"')


def test_a_live_data_document_without_the_reader_menu_still_carries_the_status_bar(
    data_client, reader_state, monkeypatch, users
):
    """The status bar is where a refused token renewal is shown, so it must be
    on every live-data document even when the owner turned the menu off."""
    from app.artifacts import reader_auth
    from src.artifacts.secrets import mint_viewer_cookie

    reader_state["artifact"]["reader_menu"] = False
    monkeypatch.setattr(reader_auth, "_viewer_user", lambda request, host: {"id": READER})
    data_client.cookies.set("__Host-" + reader_auth.VIEWER_COOKIE, mint_viewer_cookie(READER, HOST), domain=HOST)
    body = data_client.get(f"/p/{SHARE}").text
    assert "reader-menu.js" not in body
    assert 'src="/_static/status-bar.js"' in body
    assert 'src="/_static/agnes-artifact.js"' in body


def test_a_view_as_data_token_carries_the_view_as_actor_to_the_read(data_client, reader_state, live):
    from src.source_access.principal import is_view_as

    live.mode = "viewer"
    reader_state["artifact"]["data_mode"] = "viewer"
    view_as = _token(reader_state["artifact"], read_only=True)
    assert data_client.post(f"/p/{SHARE}/data/refresh", headers=_auth(view_as)).status_code == 200
    own = _token(reader_state["artifact"])
    assert data_client.post(f"/p/{SHARE}/data/refresh", headers=_auth(own)).status_code == 200
    assert [is_view_as(v) for v in live.viewer_runs] == [True, False]


_RUN_DAY = date(2026, 11, 12)


def _fetching(reader_state, live, monkeypatch) -> dict:
    from app.coordination.memory import MemoryCoordinationBackend
    from src.artifacts import fetch_live

    _viewer(reader_state, live)
    live.fetches = ("issues",)
    live.cache = MemoryCoordinationBackend()
    gate: dict = {"failure": None}
    monkeypatch.setattr(fetch_live, "gate_failure", lambda _manifest, _viewer, _artifact: gate["failure"])
    monkeypatch.setattr(
        fetch_live,
        "plan",
        lambda _live, _artifact, _manifest, viewer: fetch_live.FetchPlan(_RUN_DAY, "d", "b", f"key-{viewer['id']}"),
    )
    return gate


def _running(live, user_id: str, *, owner: str = "run-a", recorded: str = "run-a") -> None:
    from src.artifacts import fetch_live, fetch_progress

    lease = fetch_live._lease_name(fetch_live.FetchPlan(_RUN_DAY, "d", "b", f"key-{user_id}"))
    live.cache.lease_acquire(lease, owner, ttl_s=60)
    payload = {
        "run_id": recorded,
        "fence": 1,
        "started_at": "2026-11-12T10:00:00+00:00",
        "phase": "fetching",
        "fetches": [
            {"name": "issues", "source": "Linear", "pages_received": 3, "pages_expected": None, "state": "running"}
        ],
    }
    live.cache.kv_set(fetch_progress.progress_key(lease, recorded), json.dumps(payload), ttl_s=60)


def test_fetch_progress_answers_the_callers_own_run_only(data_client, reader_state, live, monkeypatch):
    _fetching(reader_state, live, monkeypatch)
    _running(live, READER)

    own = data_client.get(f"/p/{SHARE}/fetch-progress", headers=_auth(_token(reader_state["artifact"])))
    assert own.status_code == 200, own.text
    assert own.headers["cache-control"] == "private, no-store"
    assert own.json() == {
        "state": "running",
        "phase": "fetching",
        "started_at": "2026-11-12T10:00:00+00:00",
        "fetches": [
            {"name": "issues", "source": "Linear", "pages_received": 3, "pages_expected": None, "state": "running"}
        ],
    }
    other_token = _token(reader_state["artifact"], user_id="svc")
    other = data_client.get(f"/p/{SHARE}/fetch-progress", headers=_auth(other_token))
    assert other.status_code == 200 and other.json() == {"state": "idle"}


def test_fetch_progress_is_idle_when_no_run_of_this_reader_is_current(data_client, reader_state, live, monkeypatch):
    _fetching(reader_state, live, monkeypatch)
    token = _token(reader_state["artifact"])
    assert data_client.get(f"/p/{SHARE}/fetch-progress", headers=_auth(token)).json() == {"state": "idle"}

    _running(live, READER, owner="run-b", recorded="run-a")
    assert data_client.get(f"/p/{SHARE}/fetch-progress", headers=_auth(token)).json() == {"state": "idle"}


@pytest.mark.parametrize("refusal", ["held", "revoked", "shared_mode"])
def test_fetch_progress_carries_no_counts_past_a_refusal(data_client, reader_state, live, review, monkeypatch, refusal):
    from src.artifacts import fetch_live

    gate = _fetching(reader_state, live, monkeypatch)
    _running(live, READER)
    if refusal == "held":
        review.hold = _HOLDS["pending"]
    elif refusal == "revoked":
        gate["failure"] = fetch_live.Failure("forbidden", "grant_denied", "no grant for this tool")
    else:
        reader_state["artifact"]["data_mode"] = "shared"

    response = data_client.get(f"/p/{SHARE}/fetch-progress", headers=_auth(_token(reader_state["artifact"])))
    assert response.status_code == 200 and response.json() == {"state": "idle"}


def test_a_progressive_viewer_refresh_records_one_timing_row_without_counting_as_the_routes_audit(
    data_client, reader_state, live, runs, monkeypatch
):
    from app.middleware import audit_fallback
    from src.repositories import audit_repo

    _viewer(reader_state, live)
    correlation = "refresh-timing-1"

    def timing_rows() -> list[dict]:
        rows, _ = audit_repo().query(action="artifact.data.viewer_refresh_timed", correlation_id=correlation, limit=5)
        return rows

    start = runs.start

    def started(*args, **kwargs):
        run = start(*args, **kwargs)
        for thread in threading.enumerate():
            if thread.name == "artifact-viewer-refresh":
                thread.join(timeout=5)
        return run

    counted = audit_fallback.audit_written_count
    seen_by_fallback: list[int] = []

    def written() -> int:
        seen_by_fallback.append(counted())
        return seen_by_fallback[-1]

    monkeypatch.setattr(runs, "start", started)
    monkeypatch.setattr(audit_fallback, "audit_written_count", written)
    response = data_client.post(
        f"/p/{SHARE}/data/refresh?progressive=1",
        headers={**_auth(_token(reader_state["artifact"])), "X-Request-ID": correlation},
    )
    assert response.status_code == 202, response.text
    run_id = response.json()["run_id"]
    assert _ended(runs, run_id).status == "done"
    rows = timing_rows()
    assert len(rows) == 1
    params = rows[0]["params"]
    params = json.loads(params) if isinstance(params, str) else params
    assert rows[0]["resource"] == f"artifact:{SHARE}"
    assert (params["mode"], params["status"], params["run_id"]) == ("progressive", "done", run_id)
    assert {"deps_ms", "handler_wait_ms", "handler_ms", "admit_ms", "thread_start_ms", "total_ms"} <= params.keys()
    assert seen_by_fallback == [0]


@pytest.fixture
def direct_on(monkeypatch):
    monkeypatch.setattr("src.artifacts.manifest_cache.enabled", lambda: True)


def _query(client, token, body=None, **headers):
    return client.post(
        f"/p/{SHARE}/data/query",
        headers={**_auth(token), **headers},
        json={"queries": ["revenue"], "generation": 5} if body is None else body,
    )


def _ndjson(response) -> list[dict]:
    return [json.loads(line) for line in response.text.splitlines() if line.strip()]


def test_w1_with_the_switch_off_the_direct_open_is_unavailable_and_the_manifest_does_not_offer_it(
    data_client, reader_state, live
):
    _viewer(reader_state, live)
    token = _token(reader_state["artifact"])
    assert "direct" not in data_client.get(f"/p/{SHARE}/data", headers=_auth(token)).json()
    response = _query(data_client, token)
    assert response.status_code == 404 and response.json()["error"] == "direct_unavailable"
    unparsed = data_client.post(
        f"/p/{SHARE}/data/query", headers={**_auth(token), "Content-Type": "text/plain"}, content="not json"
    )
    assert unparsed.status_code == 404 and unparsed.json()["error"] == "direct_unavailable"
    assert (live.direct_runs, live.direct_charges) == ([], 0)


def test_a_direct_open_streams_each_result_then_done_uncompressed_and_unkept(
    data_client, reader_state, live, direct_on
):
    _viewer(reader_state, live)
    token = _token(reader_state["artifact"])
    manifest = data_client.get(f"/p/{SHARE}/data", headers=_auth(token)).json()
    assert manifest["direct"] is True and manifest["numbers"] is False
    response = _query(data_client, token, **{"Accept-Encoding": "gzip"})
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/x-ndjson")
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["x-accel-buffering"] == "no" and "content-encoding" not in response.headers
    assert _ndjson(response) == [
        {"name": "revenue", "generation": 5, "columns": ["n"], "rows": [[7]], "row_count": 1},
        {"done": True, "generation": 5},
    ]
    assert [viewer["id"] for viewer in live.direct_runs] == [READER] and live.direct_charges == 1
    assert live.viewer_runs == []


def test_w2_a_shared_report_has_no_direct_open(data_client, reader_state, live, direct_on):
    token = _token(reader_state["artifact"])
    assert "direct" not in data_client.get(f"/p/{SHARE}/data", headers=_auth(token)).json()
    response = _query(data_client, token)
    assert response.status_code == 404 and response.json()["error"] == "direct_unavailable"
    assert live.direct_runs == []


@pytest.mark.parametrize("hold", ["pending", "flagged", "author"])
def test_w3_a_held_version_is_refused_before_any_query_runs(data_client, reader_state, live, review, direct_on, hold):
    _viewer(reader_state, live)
    review.hold = _HOLDS[hold]
    token = _token(reader_state["artifact"], version_number=2)
    assert "direct" not in data_client.get(f"/p/{SHARE}/data", headers=_auth(token)).json()
    response = _query(data_client, token)
    assert response.status_code == 409 and response.json()["error"] == _HOLDS[hold]["error"]
    assert (live.direct_runs, live.direct_charges) == ([], 0)
    assert review.calls[-1] == 2


@pytest.mark.parametrize(
    ("body", "status", "code"),
    [
        ({"queries": ["nope"], "generation": 1}, 400, "no_such_query"),
        ({"queries": ["revenue", "revenue"], "generation": 1}, 400, "invalid_body"),
        ({"queries": "revenue", "generation": 1}, 400, "invalid_body"),
        ({"queries": [], "generation": 1}, 400, "invalid_body"),
        ({"queries": ["revenue"], "generation": "1"}, 400, "invalid_body"),
        ({"queries": ["revenue"]}, 400, "invalid_body"),
    ],
)
def test_w6_a_malformed_request_runs_nothing(data_client, reader_state, live, direct_on, body, status, code):
    _viewer(reader_state, live)
    response = _query(data_client, _token(reader_state["artifact"]), body)
    assert response.status_code == status and response.json()["error"] == code
    assert (live.direct_runs, live.direct_charges) == ([], 0)


def test_w6_a_body_that_is_not_json_is_refused(data_client, reader_state, live, direct_on):
    _viewer(reader_state, live)
    response = data_client.post(
        f"/p/{SHARE}/data/query",
        headers={**_auth(_token(reader_state["artifact"])), "Content-Type": "text/plain"},
        content=json.dumps({"queries": ["revenue"], "generation": 1}),
    )
    assert response.status_code == 415 and live.direct_runs == []


@pytest.mark.parametrize(
    ("status", "code"), [(403, "filter_not_allowed"), (409, "metric_lapsed"), (422, "parameter_out_of_range")]
)
def test_a_refused_variant_answers_its_own_error_line_and_charges_only_the_open(
    data_client, reader_state, live, direct_on, status, code
):
    from types import SimpleNamespace

    from src.artifacts.compute import DirectItem

    _viewer(reader_state, live)
    revenue = SimpleNamespace(name="revenue")
    live.planned = [
        DirectItem(query=revenue),
        DirectItem(query=revenue, item=1, refusal=ArtifactError(code, status, "no")),
    ]
    body = {"queries": ["revenue", {"name": "revenue", "filters": {"country": ["CZ"]}}], "generation": 2}
    response = _query(data_client, _token(reader_state["artifact"]), body)
    assert response.status_code == 200, response.text
    lines = _ndjson(response)
    assert {"name": "revenue", "generation": 2, "item": 1, "error": {"code": code, "status": status}} in lines
    assert live.charged == [(1, 0)]


def test_a_request_of_only_refused_variants_charges_nothing(data_client, reader_state, live, direct_on):
    from types import SimpleNamespace

    from src.artifacts.compute import DirectItem

    _viewer(reader_state, live)
    refused = DirectItem(
        query=SimpleNamespace(name="revenue"), item=0, refusal=ArtifactError("filter_not_allowed", 403, "no")
    )
    live.planned = [refused]
    body = {"queries": [{"name": "revenue", "filters": {"country": ["CZ"]}}], "generation": 2}
    assert _query(data_client, _token(reader_state["artifact"]), body).status_code == 200
    assert live.charged == [(0, 0)]


def test_with_the_switch_off_a_variant_request_is_unavailable_and_plans_nothing(data_client, reader_state, live):
    _viewer(reader_state, live)
    live.item_refusal = AssertionError("planned with the switch off")
    body = {"queries": [{"name": "revenue", "params": {"from": "2026-01-01"}}], "generation": 2}
    response = _query(data_client, _token(reader_state["artifact"]), body)
    assert response.status_code == 404 and response.json()["error"] == "direct_unavailable"
    assert (live.direct_runs, live.direct_charges) == ([], 0)


def test_a_mixed_direct_request_charges_each_variant_and_records_each_filtered_run_without_values(
    data_client, reader_state, live, direct_on
):
    from types import SimpleNamespace

    from src.artifacts.compute import DirectItem
    from src.repositories import audit_repo
    from tests._wait import wait_until

    _viewer(reader_state, live)
    revenue = SimpleNamespace(name="revenue")
    plan = SimpleNamespace(query=revenue, filter_keys=("country",), used_range=True, param_names=())
    live.planned = [DirectItem(query=revenue), DirectItem(query=revenue, item=1, plan=plan)]
    correlation = "direct-variant-audit"
    body = {
        "queries": ["revenue", {"name": "revenue", "filters": {"country": ["Secret Co"]}, "time_range": None}],
        "generation": 2,
    }
    response = _query(data_client, _token(reader_state["artifact"]), body, **{"X-Request-ID": correlation})
    assert response.status_code == 200, response.text
    assert [line.get("name") for line in _ndjson(response)] == ["revenue", "revenue", None]
    assert live.charged == [(1, 1)]

    def rows() -> list[dict]:
        found, _ = audit_repo().query(action="artifact.data.filtered_run", correlation_id=correlation, limit=5)
        return found

    wait_until(lambda: len(rows()) == 1, timeout=10)
    params = rows()[0]["params"]
    params = json.loads(params) if isinstance(params, str) else params
    assert params == {
        "query": "revenue",
        "filter_keys": ["country"],
        "time_range": True,
        "param_names": [],
        "status": "ready",
        "surface": "reader_host",
        "mode": "direct",
    }
    assert "Secret Co" not in json.dumps(rows()[0], default=str)


def test_a_request_of_only_variants_charges_no_open(data_client, reader_state, live, direct_on):
    from types import SimpleNamespace

    from src.artifacts.compute import DirectItem

    _viewer(reader_state, live)
    revenue = SimpleNamespace(name="revenue")
    plan = SimpleNamespace(query=revenue, filter_keys=(), used_range=False, param_names=("from",))
    live.planned = [DirectItem(query=revenue, item=0, plan=plan), DirectItem(query=revenue, item=1, plan=plan)]
    body = {
        "queries": [
            {"name": "revenue", "params": {"from": "2026-01-01"}},
            {"name": "revenue", "params": {"from": "x"}},
        ],
        "generation": 2,
    }
    assert _query(data_client, _token(reader_state["artifact"]), body).status_code == 200
    assert live.charged == [(0, 2)]


@pytest.mark.parametrize("case", ["expired", "share_moved", "trashed", "no_token", "public_snapshot_reader"])
def test_w11_a_caller_without_a_live_data_token_is_refused_before_streaming(
    data_client, reader_state, live, direct_on, case
):
    _viewer(reader_state, live)
    pub = reader_state["artifact"]
    token = _token(pub, ttl_s=-10) if case == "expired" else _token(pub)
    if case == "share_moved":
        pub["share_generation"] = 1
    if case == "trashed":
        pub["status"] = "trashed"
    if case == "public_snapshot_reader":
        pub.update(visibility="public", instance_audience="shared")
    headers = {} if case in ("no_token", "public_snapshot_reader") else _auth(token)
    response = data_client.post(
        f"/p/{SHARE}/data/query", headers=headers, json={"queries": ["revenue"], "generation": 1}
    )
    assert response.status_code in (401, 403, 404), response.text
    assert live.direct_runs == [] and live.direct_charges == 0


class _Request:
    def __init__(self, gone: bool = False) -> None:
        self.gone = gone

    async def is_disconnected(self) -> bool:
        return self.gone


def _start(live, *, reader: str, generation: int = 3, buffered: int = 4, stall_s: float = 5.0):
    import asyncio
    from types import SimpleNamespace

    from app.artifacts import direct_stream
    from src.artifacts import compute

    context = SimpleNamespace(
        artifact={"id": "a1"}, user={"id": reader}, user_id=reader, origin=compute.HttpOrigin(_Request())
    )
    queue: asyncio.Queue = asyncio.Queue()
    admission = compute.admit(reader)
    run = compute.ComputeRun(
        FakeCore(live),
        context,
        [],
        generation=generation,
        purpose="open",
        lane="interactive",
        emit=direct_stream.sink(asyncio.get_running_loop(), queue),
        timing=None,
        admission=admission,
        buffered=buffered,
        stall_s=stall_s,
    )
    run.queue = queue
    run.start()
    return run, admission


def _lines(run, request):
    from app.artifacts import direct_stream

    return direct_stream._lines(run, run.queue, request)


def test_w12_the_first_line_is_yielded_while_later_queries_still_run():
    import asyncio

    release = threading.Event()
    finished = threading.Event()

    class Live:
        def run_direct(self, artifact, viewer, queries, *, generation, emit, cancelled, room, **kwargs):
            emit(b'{"name":"fast"}\n')
            release.wait(10)
            emit(b'{"name":"slow"}\n')
            finished.set()

    async def first_two() -> tuple[bytes, bool, bytes]:
        run, _ = _start(Live(), reader="w12")
        lines = _lines(run, _Request())
        first = await lines.__anext__()
        early = finished.is_set()
        release.set()
        second = await lines.__anext__()
        done = await lines.__anext__()
        await lines.aclose()
        return first, early, second + done

    first, early, rest = asyncio.run(first_two())
    assert first == b'{"name":"fast"}\n' and early is False
    assert rest == b'{"name":"slow"}\n{"done":true,"generation":3}\n'


def test_w8_a_reader_who_leaves_stops_the_stream_and_cancels_what_has_not_started():
    import asyncio

    from app.artifacts import direct_stream

    seen: dict = {}
    stopped = threading.Event()

    class Live:
        def run_direct(self, artifact, viewer, queries, *, generation, emit, cancelled, room, **kwargs):
            seen["cancelled"] = cancelled
            stopped.wait(10)

    async def drain() -> list[bytes]:
        run, _ = _start(Live(), reader="w8")
        return [line async for line in _lines(run, _Request(gone=True))]

    original = direct_stream.DISCONNECT_CHECK_S
    direct_stream.DISCONNECT_CHECK_S = 0.05
    try:
        assert asyncio.run(drain()) == []
    finally:
        direct_stream.DISCONNECT_CHECK_S = original
    assert seen["cancelled"].is_set()
    stopped.set()


class _ManyLines:
    def run_direct(self, artifact, viewer, queries, *, generation, emit, cancelled, room, stalled=None, **kwargs):
        from src.artifacts.compute import _took_room

        for index in range(6):
            if not _took_room(room, cancelled, stalled):
                return
            emit(json.dumps({"name": f"q{index}", "generation": generation}).encode() + b"\n")


def test_an_open_whose_answer_is_never_read_gives_up_and_releases_its_admission():
    import asyncio

    from src.artifacts import compute

    async def never_read():
        run, admission = _start(_ManyLines(), reader="never-read", buffered=2, stall_s=0.2)
        await asyncio.to_thread(run.producer.join, 10)
        return run, admission

    run, admission = asyncio.run(never_read())
    assert admission not in compute._ADMISSIONS
    assert run.cancelled.is_set()
    assert not run.producer.is_alive()


def test_a_running_open_keeps_its_admission_until_its_work_ends_and_releases_it_once(monkeypatch):
    import asyncio

    from src.artifacts import compute

    proceed = threading.Event()
    entered = threading.Event()
    released: list[str] = []
    plain_release = compute.release

    def counted(admission: str) -> None:
        released.append(admission)
        plain_release(admission)

    monkeypatch.setattr(compute, "release", counted)

    class Slow:
        def run_direct(self, artifact, viewer, queries, *, generation, emit, cancelled, room, **kwargs):
            entered.set()
            assert proceed.wait(10)
            emit(b'{"name":"slow"}\n')

    async def stream():
        run, admission = _start(Slow(), reader="slow-reader")
        await asyncio.to_thread(entered.wait, 10)
        held_while_running = admission in compute._ADMISSIONS
        proceed.set()
        lines = [line async for line in _lines(run, _Request())]
        return run, admission, held_while_running, lines

    run, admission, held_while_running, lines = asyncio.run(stream())
    run.producer.join(5)
    assert held_while_running is True
    assert lines[-1] == b'{"done":true,"generation":3}\n'
    assert released == [admission] and admission not in compute._ADMISSIONS


def test_an_open_keeps_its_admission_until_its_buffered_answer_has_been_taken():
    import asyncio

    from src.artifacts import compute

    returned = threading.Event()

    class Quick:
        def run_direct(self, artifact, viewer, queries, *, generation, emit, cancelled, room, **kwargs):
            emit(b'{"name":"quick"}\n')
            returned.set()

    async def stream():
        run, admission = _start(Quick(), reader="buffered-reader", stall_s=30)
        await asyncio.to_thread(returned.wait, 10)
        held_after_work = admission in compute._ADMISSIONS
        lines = [line async for line in _lines(run, _Request())]
        await asyncio.to_thread(run.producer.join, 10)
        return admission, held_after_work, lines

    admission, held_after_work, lines = asyncio.run(stream())
    assert held_after_work is True
    assert lines == [b'{"name":"quick"}\n', b'{"done":true,"generation":3}\n']
    assert admission not in compute._ADMISSIONS


def test_a_reader_who_keeps_taking_answers_is_never_cut_off_by_a_total_deadline(monkeypatch):
    import asyncio

    from src.artifacts import compute

    now = {"t": 0.0}
    monkeypatch.setattr(compute, "_clock", lambda: now["t"])

    class Three:
        def run_direct(self, artifact, viewer, queries, *, generation, emit, cancelled, room, **kwargs):
            for index in range(3):
                emit(json.dumps({"name": f"q{index}"}).encode() + b"\n")

    async def stream():
        run, _ = _start(Three(), reader="steady-reader", stall_s=60)
        lines = _lines(run, _Request())
        taken = []
        for at in (10.0, 50.0, 90.0, 130.0):
            now["t"] = at
            taken.append(await lines.__anext__())
        with pytest.raises(StopAsyncIteration):
            await lines.__anext__()
        await asyncio.to_thread(run.producer.join, 10)
        return run, taken

    run, taken = asyncio.run(stream())
    assert taken[-1] == b'{"done":true,"generation":3}\n'
    assert not run.stalled() and run.status == "done"


def test_a_reader_session_that_may_not_read_as_a_person_is_refused_before_any_charge(
    data_client, reader_state, live, direct_on
):
    _viewer(reader_state, live)
    live.session_refusal = ArtifactError("person_session_required", 403, "only the person may read this")
    response = _query(data_client, _token(reader_state["artifact"]))
    assert response.status_code == 403 and response.json()["error"] == "person_session_required"
    assert (live.direct_runs, live.direct_charges) == ([], 0)


@pytest.mark.parametrize("held_by", ["reader", "process"])
def test_too_many_direct_opens_in_flight_are_refused_before_any_charge(
    data_client, reader_state, live, direct_on, held_by
):
    from app.artifacts import viewer_refresh_runs
    from src.artifacts import compute

    _viewer(reader_state, live)
    if held_by == "reader":
        holders = [READER] * viewer_refresh_runs.MAX_ACTIVE_PER_READER
    else:
        holders = [f"other-{i}" for i in range(viewer_refresh_runs.MAX_ACTIVE)]
    admissions = [compute.admit(holder) for holder in holders]
    try:
        response = _query(data_client, _token(reader_state["artifact"]))
    finally:
        for admission in admissions:
            compute.release(admission)
    assert response.status_code == 429 and response.json()["error"] == "direct_open_busy"
    assert (live.direct_runs, live.direct_charges) == ([], 0)
    assert _query(data_client, _token(reader_state["artifact"])).status_code == 200


@pytest.mark.parametrize(
    ("content_type", "content"), [("application/json", "{not json"), ("text/plain", '{"queries":["revenue"]}')]
)
def test_a_body_refused_before_planning_still_writes_its_timing(
    data_client, reader_state, live, direct_on, monkeypatch, content_type, content
):
    from src.artifacts import refresh_timing

    finished: list[dict] = []
    monkeypatch.setattr(
        refresh_timing, "finish", lambda timing, *, status, error_type=None: finished.append({"status": status})
    )
    _viewer(reader_state, live)
    response = data_client.post(
        f"/p/{SHARE}/data/query",
        headers={**_auth(_token(reader_state["artifact"])), "Content-Type": content_type},
        content=content,
    )
    assert response.status_code in (400, 415)
    assert finished == [{"status": "refused"}]


@pytest.mark.parametrize(("fetches", "numbers"), [((), False), (("orders_api",), True)])
def test_check_numbers_is_hidden_only_where_the_report_opens_directly(live, monkeypatch, fetches, numbers):
    from types import SimpleNamespace

    from app.api import artifacts_reader

    monkeypatch.setattr("src.artifacts.manifest_cache.enabled", lambda: True)
    monkeypatch.setattr("app.instance_config.get_metric_governance_enabled", lambda: True)
    monkeypatch.setattr(
        "src.repositories.artifacts_repo",
        lambda: SimpleNamespace(get_version=lambda artifact_id, number: {"queries_metrics": [{"name": "revenue"}]}),
    )
    live.fetches = fetches
    pub = {"id": "a1", "data_mode": "viewer", "head_version": 1}
    assert artifacts_reader.verifiable_numbers_capability(pub, signed_in=True, live=live) is numbers


def test_a_render_job_token_is_never_offered_the_direct_open(live, direct_on):
    from types import SimpleNamespace

    from app.api import artifacts_reader

    pub = {"id": "a1", "data_mode": "viewer"}
    rendered = SimpleNamespace(artifact=pub, user={"id": READER}, claims={"bnd": {"sb": "render"}})
    browser = SimpleNamespace(artifact=pub, user={"id": READER}, claims={"bnd": {"sb": "cookie"}})
    assert artifacts_reader.direct_open_offered(rendered, live) is False
    assert artifacts_reader.direct_open_offered(browser, live) is True
    from app.artifacts.reader_auth import DataContext
    from src.artifacts.compute import ArtifactCompute, ComputeContext

    verified = DataContext(artifact=pub, user={"id": READER}, level="read", claims=rendered.claims, current_version=1)
    rendering = ComputeContext.for_reader(verified, object())
    with pytest.raises(ArtifactError) as exc:
        ArtifactCompute(live).refuse_unavailable(rendering)
    assert exc.value.code == "direct_unavailable"


def test_an_oversized_direct_open_body_is_refused_before_admission(data_client, reader_state, live, direct_on):
    _viewer(reader_state, live)
    names = [f"q{index:05d}" for index in range(8000)]
    response = data_client.post(
        f"/p/{SHARE}/data/query",
        headers={**_auth(_token(reader_state["artifact"])), "Content-Type": "application/json"},
        content=json.dumps({"queries": names, "generation": 1}),
    )
    assert response.status_code == 413 and response.json()["error"] == "body_too_large"
    assert (live.direct_runs, live.direct_charges) == ([], 0)
