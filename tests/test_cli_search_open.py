"""`agnes search` prints each hit's `open` routing (spec §5.9).

All network calls are monkeypatched — no running server required.
"""

from __future__ import annotations

from unittest.mock import patch

from typer.testing import CliRunner

from cli.commands.search import search_app

runner = CliRunner()

_BODY_WITH_OPEN = {
    "query": "invoices",
    "results": [
        {
            "type": "chunk",
            "score": 1.0,
            "filename": "billing.md",
            "ordinal": 0,
            "text": "Invoices are generated monthly.",
            "open": {"path": "/library"},
        },
        {
            "type": "table",
            "score": 0.5,
            "table_id": "t_orders",
            "name": "orders",
            "pivot_hint": "structured data — query with SQL via `agnes query`, table id: t_orders",
            "open": {"path": "/catalog/t/t_orders"},
        },
        {
            "type": "metric",
            "score": 0.7,
            "id": "revenue/mrr",
            "name": "mrr",
            "display_name": "Monthly Recurring Revenue",
            "category": "revenue",
            "description": "Total MRR from active subscriptions.",
            "open": {"path": "/semantic-layer?tab=all_metrics"},
        },
        {
            "type": "glossary",
            "score": 0.5,
            "id": "kb/m/churn",
            "term": "Churn Rate",
            "definition": "Percent of customers lost in a period.",
            "open": {"path": "/semantic-layer?tab=all_glossary"},
        },
        {
            "type": "knowledge",
            "score": 0.6,
            "id": "ki1",
            "title": "Billing policy",
            "snippet": "We invoice monthly.",
            "open": {"path": "/corporate-memory"},
        },
        {
            "type": "plugin",
            "score": 0.9,
            "id": "curated-mp/billing-helper",
            "name": "billing-helper",
            "display_name": "Billing Helper",
            "description": "Automates monthly invoicing.",
            "open": {"native": {"destination": "library", "key": "plugin:curated-mp/billing-helper"}},
        },
    ],
}


def test_a_path_route_prints_the_web_destination():
    with patch("cli.commands.search.api_get_json", return_value=_BODY_WITH_OPEN):
        r = runner.invoke(search_app, ["invoices"])
    assert r.exit_code == 0, r.output
    assert "[web: /library]" in r.output
    assert "[web: /catalog/t/t_orders]" in r.output
    assert "[web: /semantic-layer?tab=all_metrics]" in r.output
    assert "[web: /semantic-layer?tab=all_glossary]" in r.output
    assert "[web: /corporate-memory]" in r.output


def test_a_native_route_prints_the_library_key_not_a_web_path():
    with patch("cli.commands.search.api_get_json", return_value=_BODY_WITH_OPEN):
        r = runner.invoke(search_app, ["invoices"])
    assert r.exit_code == 0, r.output
    assert "[native: plugin:curated-mp/billing-helper]" in r.output
    plugin_line = next(line for line in r.output.splitlines() if "Billing Helper" in line)
    assert "[web:" not in plugin_line


def test_a_hit_with_no_open_field_prints_no_routing_suffix():
    """`--scope local` results (offline `local_search`) carry no `open` field
    — the renderer must stay silent about routing rather than guessing."""
    body = {
        "query": "invoices",
        "results": [
            {
                "type": "chunk",
                "score": 1.0,
                "filename": "billing.md",
                "ordinal": 0,
                "text": "Invoices are generated monthly.",
            }
        ],
    }
    with patch("cli.commands.search.api_get_json", return_value=body):
        r = runner.invoke(search_app, ["invoices"])
    assert r.exit_code == 0, r.output
    assert "[web:" not in r.output
    assert "[native:" not in r.output
