"""Unit tests for `src/semantic/cache_render.py` (semantic-layer physical
cache, Fáze 1). Pure transformation over `semantic_models` row dicts — no
database, mirrors `tests/test_data_semantics_scaffold.py`'s posture.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import yaml

from src.semantic.cache_render import (
    DEFAULT_TTL_SECONDS,
    cache_is_stale,
    read_cache_header,
    render_semantic_cache,
)

GENERATED_AT = "2026-08-26T12:00:00Z"


def _row(
    *,
    slug="retail",
    name="retail",
    description="Retail semantic model.",
    content_hash="abc123",
    source="manual",
    source_ref=None,
    models=None,
):
    if models is None:
        models = [
            {
                "name": name,
                "description": description,
                "datasets": [
                    {
                        "name": "orders",
                        "source": "db.public.orders",
                        "fields": [{"name": "region", "expression": {"dialects": []}}],
                    }
                ],
                "metrics": [
                    {
                        "name": "revenue",
                        "description": "Total revenue across all orders, no filters applied by default.",
                        "expression": {"dialects": [{"dialect": "ANSI_SQL", "expression": "SUM(amount)"}]},
                    }
                ],
            }
        ]
    return {
        "slug": slug,
        "name": name,
        "description": description,
        "content_hash": content_hash,
        "source": source,
        "source_ref": source_ref,
        "document_json": {"semantic_model": models},
    }


def test_renders_brief_tables_and_metrics_for_one_model():
    files = render_semantic_cache([_row()], generated_at=GENERATED_AT)

    assert set(files) == {
        "retail/_brief.md",
        "retail/tables/orders.yml",
        "retail/metrics/revenue.yml",
    }
    assert "# retail" in files["retail/_brief.md"]
    assert "orders" in files["retail/_brief.md"]
    assert "revenue" in files["retail/_brief.md"]


def test_brief_is_last_in_write_order_for_each_slug():
    """Devin review (PR #2519): `cli/lib/pull.py::_sync_semantic_cache`
    writes `files.items()` sequentially with no atomic rename step, and
    `cache-status` treats `_brief.md`'s header as a proxy for the whole
    model directory. If `_brief.md` were written FIRST, a pull interrupted
    partway through a model would leave a fresh brief header next to stale
    table/metric files, and `cache-status` would wrongly report "fresh".
    Writing it last means dict (== write) order always finishes a slug's
    other files before its brief header is the one on disk."""
    files = render_semantic_cache([_row()], generated_at=GENERATED_AT)
    keys = list(files.keys())
    assert keys[-1] == "retail/_brief.md", f"_brief.md must be the last file written for its slug, got order {keys}"


def test_no_glossary_file_when_document_declares_no_terms():
    files = render_semantic_cache([_row()], generated_at=GENERATED_AT)
    assert "retail/glossary.md" not in files


def test_glossary_file_written_from_custom_extensions():
    models = [
        {
            "name": "retail",
            "datasets": [{"name": "orders", "source": "db.public.orders"}],
            "custom_extensions": [
                {
                    "vendor_name": "AGNES",
                    "data": json.dumps({"glossary": [{"term": "ARR", "definition": "Annual recurring revenue."}]}),
                }
            ],
        }
    ]
    files = render_semantic_cache([_row(models=models)], generated_at=GENERATED_AT)

    assert "retail/glossary.md" in files
    body = files["retail/glossary.md"]
    assert "## ARR" in body
    assert "Annual recurring revenue." in body


def test_header_carries_generated_at_content_hash_slug_and_ttl():
    files = render_semantic_cache([_row(content_hash="deadbeef")], generated_at=GENERATED_AT, ttl_seconds=3600)

    for relpath in ("retail/tables/orders.yml", "retail/metrics/revenue.yml"):
        text = files[relpath]
        assert f"generated_at: {GENERATED_AT}" in text
        assert "content_hash: deadbeef" in text
        assert "source_slug: retail" in text
        assert "ttl_seconds: 3600" in text

    brief = files["retail/_brief.md"]
    assert f"generated_at: {GENERATED_AT}" in brief
    assert "content_hash: deadbeef" in brief


def test_default_ttl_is_24_hours():
    assert DEFAULT_TTL_SECONDS == 24 * 60 * 60


def test_table_and_metric_files_are_valid_yaml_round_tripping_the_document():
    files = render_semantic_cache([_row()], generated_at=GENERATED_AT)

    table = yaml.safe_load(files["retail/tables/orders.yml"])
    assert table["name"] == "orders"
    assert table["source"] == "db.public.orders"

    metric = yaml.safe_load(files["retail/metrics/revenue.yml"])
    assert metric["name"] == "revenue"
    assert metric["expression"]["dialects"][0]["expression"] == "SUM(amount)"


def test_multiple_rows_render_into_separate_slug_directories():
    files = render_semantic_cache(
        [_row(slug="retail", name="retail"), _row(slug="finance", name="finance", content_hash="h2")],
        generated_at=GENERATED_AT,
    )
    assert "retail/_brief.md" in files
    assert "finance/_brief.md" in files


def test_row_with_no_slug_is_skipped():
    row = _row()
    row["slug"] = ""
    assert render_semantic_cache([row], generated_at=GENERATED_AT) == {}


def test_names_that_are_not_a_single_path_segment_get_an_encoded_file_name():
    row = _row()
    model = row["document_json"]["semantic_model"][0]
    model["datasets"] += [{"name": ".."}, {"name": "a\\b"}]
    model["metrics"] += [{"name": "../../evil"}, {"name": "Net/Revenue"}, {"name": "Net%2FRevenue"}]
    files = render_semantic_cache([row], generated_at=GENERATED_AT)
    assert sorted(files) == [
        "retail/_brief.md",
        "retail/metrics/%2E%2E%2F%2E%2E%2Fevil.yml",
        "retail/metrics/Net%252FRevenue.yml",
        "retail/metrics/Net%2FRevenue.yml",
        "retail/metrics/revenue.yml",
        "retail/tables/%2E%2E.yml",
        "retail/tables/a%5Cb.yml",
        "retail/tables/orders.yml",
    ]
    assert "name: Net/Revenue" in files["retail/metrics/Net%2FRevenue.yml"]


def test_row_whose_slug_is_not_a_single_path_segment_is_skipped():
    rows = [_row(slug=".."), _row(slug="a/b"), _row(slug="Revenue%2026")]
    files = render_semantic_cache(rows, generated_at=GENERATED_AT)
    assert {path.split("/")[0] for path in files} == {"Revenue%2026"}


def test_row_with_no_document_json_still_renders_an_empty_brief_not_raised():
    """The caller (``_accessible_valid_rows``) already filters out rows with
    no ``document_json`` before this module ever sees them — but the
    renderer itself must degrade gracefully rather than raise, matching the
    never-guess/never-crash posture of the rest of the document-reading
    surface (`src/semantic_context.py`)."""
    row = _row()
    row["document_json"] = None
    files = render_semantic_cache([row], generated_at=GENERATED_AT)
    assert set(files) == {"retail/_brief.md"}
    assert "No datasets declared." in files["retail/_brief.md"]
    assert "No metrics declared." in files["retail/_brief.md"]


def test_empty_rows_list_renders_nothing():
    assert render_semantic_cache([], generated_at=GENERATED_AT) == {}
    assert render_semantic_cache(None, generated_at=GENERATED_AT) == {}


# ---------------------------------------------------------------------------
# read_cache_header — the read-side counterpart of _header_fields
# ---------------------------------------------------------------------------


def test_read_cache_header_round_trips_yaml_style_header(tmp_path):
    files = render_semantic_cache([_row(content_hash="deadbeef")], generated_at=GENERATED_AT, ttl_seconds=3600)
    path = tmp_path / "orders.yml"
    path.write_text(files["retail/tables/orders.yml"])

    header = read_cache_header(path)

    assert header == {
        "generated_at": GENERATED_AT,
        "content_hash": "deadbeef",
        "source_slug": "retail",
        "ttl_seconds": 3600,
    }


def test_read_cache_header_round_trips_md_style_header(tmp_path):
    files = render_semantic_cache([_row(content_hash="deadbeef")], generated_at=GENERATED_AT, ttl_seconds=3600)
    path = tmp_path / "_brief.md"
    path.write_text(files["retail/_brief.md"])

    header = read_cache_header(path)

    assert header == {
        "generated_at": GENERATED_AT,
        "content_hash": "deadbeef",
        "source_slug": "retail",
        "ttl_seconds": 3600,
    }


def test_read_cache_header_missing_file_returns_none(tmp_path):
    assert read_cache_header(tmp_path / "nope.md") is None


def test_read_cache_header_missing_key_returns_none(tmp_path):
    path = tmp_path / "_brief.md"
    path.write_text("<!--\ngenerated_at: 2026-08-26T12:00:00Z\ncontent_hash: abc\nsource_slug: retail\n-->\n\nbody\n")
    assert read_cache_header(path) is None


# ---------------------------------------------------------------------------
# cache_is_stale
# ---------------------------------------------------------------------------


def test_cache_is_stale_false_when_freshly_generated():
    now = datetime(2026, 8, 26, 12, 30, 0, tzinfo=UTC)
    header = {"generated_at": GENERATED_AT, "content_hash": "h", "source_slug": "retail", "ttl_seconds": 3600}
    assert cache_is_stale(header, now=now) is False


def test_cache_is_stale_true_once_ttl_has_elapsed():
    now = datetime(2026, 8, 26, 12, 0, 0, tzinfo=UTC) + timedelta(seconds=3601)
    header = {"generated_at": GENERATED_AT, "content_hash": "h", "source_slug": "retail", "ttl_seconds": 3600}
    assert cache_is_stale(header, now=now) is True


def test_cache_is_stale_true_for_unparsable_generated_at():
    header = {"generated_at": "not-a-date", "content_hash": "h", "source_slug": "retail", "ttl_seconds": 3600}
    assert cache_is_stale(header) is True
