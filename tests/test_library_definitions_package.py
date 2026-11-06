from app import library_definitions as defs


class _Metrics:
    def list(self):
        return [
            {
                "id": "m/win_rate",
                "name": "win_rate",
                "display_name": "Win Rate",
                "table_name": "deals",
                "synonyms": ["WR"],
            },
            {"id": "m/other", "name": "other", "display_name": "Other", "table_name": "elsewhere"},
        ]


class _Glossary:
    def list(self, limit=0):
        return [
            {"id": "g/wr", "term": "WR", "definition": "How often we win."},
            {"id": "g/unrelated", "term": "Unrelated", "definition": "x"},
        ]


def test_package_definitions_lists_metrics_on_its_tables_and_matching_terms(monkeypatch):
    monkeypatch.setattr(defs, "get_accessible_tables", lambda user, conn: None)
    monkeypatch.setattr(defs, "metric_repo", lambda: _Metrics())
    monkeypatch.setattr(defs, "glossary_repo", lambda: _Glossary())
    monkeypatch.setattr(defs, "approved_metric_ids", lambda ids: {"m/win_rate"})
    monkeypatch.setattr("app.api.metrics._first_inaccessible_table", lambda metric, allowed: None)

    out = defs.package_definitions(["deals"], {"id": "u"}, None)

    assert [(d["kind"], d["id"], d["certified"]) for d in out] == [
        ("metric", "m/win_rate", True),
        ("term", "g/wr", False),
    ]


def test_package_definitions_is_empty_for_a_package_without_tables():
    assert defs.package_definitions([], {"id": "u"}, None) == []
