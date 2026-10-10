"""Tests for `agnes admin conversations export` (design 2026-09-08 §3.12).

Pure CLI-logic tests: `cli.commands.admin_conversations.api_get` is
monkeypatched to a fake sequence of canned HTTP responses (no app, no
database) so these exercise the pagination-following/`--out`/`--json`
mechanics in isolation. The route's own behaviour is covered by
``tests/db_pg/test_conversation_export_pg.py`` and
``tests/test_conversation_export_api.py``.
"""

from __future__ import annotations

import json

import httpx

import cli.commands.admin_conversations as mod
from tests._cli import CliRunner


def _ndjson_page(records: list[dict], *, next_cursor: str | None = None) -> httpx.Response:
    body = "".join(json.dumps(r) + "\n" for r in records)
    headers = {"X-Next-Cursor": next_cursor} if next_cursor else {}
    return httpx.Response(200, text=body, headers=headers)


def _fake_pages(pages: list[httpx.Response]):
    """A stand-in for ``api_get`` that returns ``pages`` in order,
    regardless of the params passed (the pagination logic is what is under
    test, not the server-side filtering)."""
    calls: list[dict] = []
    it = iter(pages)

    def _get(path, **kwargs):
        calls.append(kwargs.get("params") or {})
        return next(it)

    _get.calls = calls
    return _get


def test_out_file_is_written_with_every_page(tmp_path, monkeypatch):
    page1 = _ndjson_page([{"thread_id": "a"}, {"thread_id": "b"}], next_cursor="cur1")
    page2 = _ndjson_page([{"thread_id": "c"}])
    fake = _fake_pages([page1, page2])
    monkeypatch.setattr(mod, "api_get", fake)

    out = tmp_path / "export.jsonl"
    result = CliRunner().invoke(mod.app, ["--since", "2026-01-01", "--out", str(out)])

    assert result.exit_code == 0, result.output
    lines = out.read_text().splitlines()
    assert [json.loads(ln)["thread_id"] for ln in lines] == ["a", "b", "c"]
    assert len(fake.calls) == 2
    assert "cursor" not in fake.calls[0]
    assert fake.calls[1]["cursor"] == "cur1"


def test_json_flag_reassembles_pages_into_one_array(tmp_path, monkeypatch):
    page1 = _ndjson_page([{"thread_id": "a"}], next_cursor="cur1")
    page2 = _ndjson_page([{"thread_id": "b"}])
    fake = _fake_pages([page1, page2])
    monkeypatch.setattr(mod, "api_get", fake)

    out = tmp_path / "export.json"
    result = CliRunner().invoke(mod.app, ["--since", "2026-01-01", "--json", "--out", str(out)])

    assert result.exit_code == 0, result.output
    payload = json.loads(out.read_text())
    assert [r["thread_id"] for r in payload] == ["a", "b"]
