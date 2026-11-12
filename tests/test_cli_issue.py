"""CLI tests for `agnes issue …` and `agnes admin issue …` (issue reporting,
step 1, Task 3).

Mocks the HTTP layer the same way ``tests/test_cli_graph.py`` /
``tests/test_cli_agent.py`` do: patch ``cli.commands.issue.api_{get,post,put}``
and ``cli.commands.admin_issue.api_{get,post}`` with a small dict-routed fake
(no live TestClient) — these are CLI-shape tests (right payload to the right
path, right output/exit code for a given API response). Server-side behaviour
is covered by ``tests/test_issues_endpoint.py`` / ``tests/db_pg/
test_issues_api_pg.py`` (Task 2).
"""

from __future__ import annotations

import json

import pytest

from cli.main import app
from tests._cli import CliRunner


@pytest.fixture
def runner():
    return CliRunner()


@pytest.fixture(autouse=True)
def tmp_config(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "config").mkdir()
    yield tmp_path


_NOT_FOUND = (404, {"detail": {"error": "issue_not_found", "message": "nope"}})


class _FakeResp:
    def __init__(self, status_code, json_data):
        self.status_code = status_code
        self._json = json_data
        self.text = "" if json_data is None else json.dumps(json_data, default=str)

    def json(self):
        return self._json


class _FakeApi:
    """Dict-routed fake for the `api_get`/`api_post`/`api_put` module
    functions — keyed by the exact path string the CLI command calls with.
    A miss answers a generic 404 `issue_not_found`, matching what the real
    API would answer for an unknown id."""

    def __init__(self):
        #: A path answers one response, or a list of them consumed in order,
        #: which is what a command that may ask the same path twice needs.
        self.get: dict[str, tuple[int, dict | None] | list[tuple[int, dict | None]]] = {}
        self.post: dict[str, tuple[int, dict | None]] = {}
        self.put: dict[str, tuple[int, dict | None]] = {}
        self.last_post_json = None
        self.last_put_bytes = None
        #: Every GET's query parameters, in order. The routing key is the path
        #: alone, so this is the only place a test can see what was asked for.
        self.get_params: list[dict] = []

    def do_get(self, path, **kwargs):
        self.get_params.append(kwargs.get("params") or {})
        answer = self.get.get(path, _NOT_FOUND)
        if isinstance(answer, list):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        status, data = answer
        return _FakeResp(status, data)

    def do_post(self, path, **kwargs):
        self.last_post_json = kwargs.get("json")
        status, data = self.post.get(path, _NOT_FOUND)
        return _FakeResp(status, data)

    def do_put(self, path, **kwargs):
        self.last_put_bytes = kwargs.get("content")
        status, data = self.put.get(path, _NOT_FOUND)
        return _FakeResp(status, data)


@pytest.fixture
def fake_api(monkeypatch):
    api = _FakeApi()
    monkeypatch.setattr("cli.commands.issue.api_get", api.do_get)
    monkeypatch.setattr("cli.commands.issue.api_post", api.do_post)
    monkeypatch.setattr("cli.commands.issue.api_put", api.do_put)
    monkeypatch.setattr("cli.commands.admin_issue.api_get", api.do_get)
    monkeypatch.setattr("cli.commands.admin_issue.api_post", api.do_post)
    return api


# ---------------------------------------------------------------------------
# agnes issue report
# ---------------------------------------------------------------------------


def test_report_prints_number_and_id(runner, fake_api):
    fake_api.post["/api/issues"] = (201, {"id": "iss_abc", "number": 42, "webhook_delivered_at": None})
    r = runner.invoke(
        app,
        ["issue", "report", "Tables render raw", "-m", "while streaming", "--url", "/chat?session=x"],
    )
    assert r.exit_code == 0, r.stderr
    assert "Filed #42 (iss_abc)" in r.stdout
    # No `kind` at all: the server's NOT NULL default decides, and a client
    # sending one would be the removed picker by another name.
    assert "kind" not in fake_api.last_post_json
    assert fake_api.last_post_json["page_url"] == "/chat?session=x"
    # No claim about webhook delivery: the creation response always predates
    # the background mirror, so any verdict printed here would be a guess.
    assert "confirmed delivery" not in r.stdout
    assert "agnes issue show 42" in r.stdout


# ---------------------------------------------------------------------------
# agnes issue list
# ---------------------------------------------------------------------------


class TestTheStatusFilterTheListSends:
    """`agnes issue list` ships separately from the instance it talks to.

    A newer CLI against an older instance is a supported state, so the token
    the CLI chose for the caller has to survive meeting an instance that has
    never heard of it. See `cli/issue_status_filter`.
    """

    _EMPTY = (200, {"data": [], "count": 0, "truncated": None})
    _REFUSED = (400, {"detail": {"error": "invalid_status", "message": "status must be one of open, resolved or all"}})

    def _sent(self, fake_api) -> list[str | None]:
        return [p.get("status") for p in fake_api.get_params]

    def test_the_token_is_the_one_the_server_names(self):
        """Spelled in `cli/` rather than imported, to keep SQLAlchemy off the
        CLI's startup path. This is the test that stands in for the import."""
        from cli import issue_status_filter
        from src.models.issue_reports import ISSUE_STATUS_ACTIVE, ISSUE_STATUSES

        assert issue_status_filter.DEFAULT == ISSUE_STATUS_ACTIVE
        assert issue_status_filter.FALLBACK in ISSUE_STATUSES

    def test_it_asks_for_every_unresolved_report(self, runner, fake_api):
        """Not `open`: the server filters on exact equality, so `open` would
        hide a report the tracker moved to `awaiting_customer`."""
        fake_api.get["/api/issues/mine"] = self._EMPTY
        assert runner.invoke(app, ["issue", "list"]).exit_code == 0
        assert self._sent(fake_api) == ["active"]

    def test_an_instance_that_refuses_the_token_is_asked_again_as_open(self, runner, fake_api):
        """And the answer is the same one there: an instance that does not know
        `active` cannot hold `awaiting_customer` either, so the retry loses no
        rows. Without it a bare `agnes issue list` exits 1 on a status the
        caller never typed."""
        fake_api.get["/api/issues/mine"] = [self._REFUSED, self._EMPTY]
        r = runner.invoke(app, ["issue", "list"])
        assert r.exit_code == 0, r.stderr
        assert self._sent(fake_api) == ["active", "open"]

    def test_a_status_the_caller_chose_is_never_rewritten(self, runner, fake_api):
        """The fallback exists for a token the caller never typed. Retrying an
        explicit one would answer a question the instance cannot answer with a
        plausible wrong list, and exit 0."""
        fake_api.get["/api/issues/mine"] = [self._REFUSED, self._EMPTY]
        r = runner.invoke(app, ["issue", "list", "--status", "awaiting_customer"])
        assert r.exit_code != 0
        assert self._sent(fake_api) == ["awaiting_customer"]

    def test_any_other_400_is_still_a_failure(self, runner, fake_api):
        """The retry reads the typed error, not the bare status, so a 400 that
        is not about the token fails once instead of twice."""
        fake_api.get["/api/issues/mine"] = [
            (400, {"detail": {"error": "invalid_limit", "message": "nope"}}),
            self._EMPTY,
        ]
        assert runner.invoke(app, ["issue", "list"]).exit_code != 0
        assert self._sent(fake_api) == ["active"]


# ---------------------------------------------------------------------------
# agnes issue show / comment
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# agnes admin issue …
# ---------------------------------------------------------------------------


class TestARefIsSafeInAUrlPathSegment:
    """A tracker key's alphabet is the TRACKER's, not ours.

    `external_key` is validated only as a non-blank string of at most 128
    characters (`app/api/support.py::_text`), so once `get` started resolving
    it, the CLI could be handed punctuation that re-shapes the request rather
    than naming a report — an unencoded `?` starts a query string and an
    unencoded `#` a fragment. The MCP tools already percent-encoded
    (`foundation_tools.py::_issue_ref`); these two did not. (Devin Review.)
    """

    def _refs(self):
        from cli.commands.admin_issue import _ref as admin_ref
        from cli.commands.issue import _ref as issue_ref

        return (issue_ref, admin_ref)

    def test_punctuation_is_encoded_not_interpolated(self):
        for ref in self._refs():
            assert ref("SUP?x=1") == "SUP%3Fx%3D1"
            assert ref("SUP/123") == "SUP%2F123"
            assert ref("SUP 123") == "SUP%20123"

    def test_a_typed_leading_hash_is_still_stripped(self):
        """`#42` is what the docstrings invite a caller to type, and `#`
        starts a fragment — it has to go before encoding, not be encoded."""
        for ref in self._refs():
            assert ref("#42") == "42"
            assert ref("42") == "42"

    def test_the_ordinary_forms_are_untouched(self):
        for ref in self._refs():
            assert ref("iss_abc123") == "iss_abc123"
            assert ref("TEAG-123") == "TEAG-123"
