from __future__ import annotations

from pathlib import Path

import pytest
from cli.lib.snapshot import SnapshotError, create_snapshot_core
from cli.v2_client import V2ClientError

from src.source_access.read_guard import PASSTHROUGH_READ_HINT

ROOT = Path(__file__).resolve().parents[1]
PAGE_JS = (ROOT / "app" / "web" / "static" / "js" / "admin" / "data_sources_page.js").read_text()
ME_CONNECTIONS = (ROOT / "app" / "web" / "templates" / "me_connections.html").read_text()


def test_subtitle_shows_bigquery_project_instead_of_missing_url():
    start = PAGE_JS.index("function _sourceSubtitle(row) {")
    body = PAGE_JS[start : PAGE_JS.index("\n}\n", start)]
    assert 'row.source_type === "bigquery"' in body
    assert "config.project" in body


def test_storage_token_fact_is_not_rendered_for_bigquery():
    marker = 'row.source_type === "bigquery" ? "" : `<div class="ds-src__fact">'
    assert marker in PAGE_JS
    tail = PAGE_JS[PAGE_JS.index(marker) :]
    assert tail.index("Storage token") < tail.index("saveRotatedToken") < tail.index("`}")


def test_passthrough_physical_path_hint_names_the_catalog():
    assert "agnes catalog" in PASSTHROUGH_READ_HINT
    assert "catalog name" in PASSTHROUGH_READ_HINT


def test_me_connections_formats_updated_timestamps():
    assert "c.updated_at | utc_minute" in ME_CONNECTIONS
    assert "s.updated_at | utc_minute" in ME_CONNECTIONS


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2026-10-03T08:54:06.347721+02:00", "2026-10-03 06:54 UTC"),
        ("2026-10-03T08:54:06", "2026-10-03 08:54 UTC"),
        ("", ""),
        (None, ""),
        ("not a date", "not a date"),
    ],
)
def test_utc_minute_filter(raw, expected):
    from app.web.router import templates

    assert templates.env.filters["utc_minute"](raw) == expected


def test_snapshot_estimate_refusal_is_printed_once(tmp_path):
    body = {"detail": {"reason": "local_copy_forbidden", "hint": "Query it with agnes query."}}

    def refuse(path, req):
        raise V2ClientError(status_code=403, body=body)

    with pytest.raises(SnapshotError) as info:
        create_snapshot_core(
            table_id="t",
            workspace=tmp_path,
            emit=lambda *a, **k: None,
            post_json=refuse,
            post_arrow=refuse,
            estimate=True,
        )
    assert info.value.message.count("Error:") == 1
    assert "local_copy_forbidden" in info.value.message
