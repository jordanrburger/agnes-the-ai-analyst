import pytest


def test_every_connector_adapter_is_mirrored_in_the_coverage_map():
    """`SEMANTIC_ADAPTER_BY_SOURCE_TYPE` is a hand-maintained mirror of the
    adapter registry, and a source type absent from it reports its semantic
    column as ``not_applicable`` — "no adapter exists for this source type"
    — which is a lie the moment one does. That is exactly how the Databricks
    metric-view adapter shipped registered, wired into the connect wizard,
    and still reported as having no adapter at all.

    ``native`` is the one legitimate absence: it serves the git/upload
    transports, which are not bound to a `source_connections` row. Anything
    else new has to be added to the map — or added to this exemption with a
    reason, deliberately.
    """
    from src.semantic.adapters import adapter_names
    from src.semantic.coverage import SEMANTIC_ADAPTER_BY_SOURCE_TYPE

    # `adapter_names()`, not `_REGISTRY`: the built-ins are a NAME table now
    # and their modules load on first use, so `_REGISTRY` holds only whatever
    # this process happens to have asked for. Names are what this guard is
    # about anyway.
    not_connection_backed = {"native", "powerbi_tmsl", "powerbi_tmdl"}
    registered = set(adapter_names()) - not_connection_backed
    mapped = set(SEMANTIC_ADAPTER_BY_SOURCE_TYPE.values())

    assert registered - mapped == set(), (
        f"adapter(s) {sorted(registered - mapped)} are registered but named by no source type in "
        "SEMANTIC_ADAPTER_BY_SOURCE_TYPE (src/semantic/coverage.py) — every connection whose "
        "type they serve will report semantic coverage as 'not_applicable'"
    )
    assert mapped - registered == set(), (
        f"SEMANTIC_ADAPTER_BY_SOURCE_TYPE names adapter(s) {sorted(mapped - registered)} that are "
        "not registered in src/semantic/adapters — those connections' semantic column would "
        "score against an adapter that cannot run"
    )


class TestUnconfiguredReason:
    """The optional pre-flight hook the sources sweep asks before importing:
    "is the connector behind this source configured at all right now?".

    Optional by design — an adapter that does not implement it is simply
    always ready — and best-effort: it is a PRE-check, so it may never be the
    thing that fails a source. Whatever it cannot answer, the import answers
    for real.
    """

    def test_the_databricks_adapter_reports_an_unconfigured_workspace(self, monkeypatch):
        from src.semantic.adapters import unconfigured_reason

        monkeypatch.setattr(
            "connectors.databricks.semantic_layer.resolve_databricks_settings",
            lambda *a, **k: None,
        )
        reason = unconfigured_reason({"adapter": "databricks_metric_views", "config": {}})
        assert reason is not None
        assert "not configured" in reason.lower()

    def test_the_snowflake_adapter_reports_an_unconfigured_account(self, monkeypatch):
        """The same shape as Databricks, and not hypothetical: the
        /admin/data-sources wizard auto-registers a `snowflake_semantic`
        source on connect, so deconfiguring Snowflake leaves exactly the same
        source-outlives-its-connector row behind."""
        from src.semantic.adapters import unconfigured_reason

        monkeypatch.setattr(
            "connectors.snowflake.settings.resolve_snowflake_settings",
            lambda *a, **k: None,
        )
        reason = unconfigured_reason({"adapter": "snowflake_semantic", "config": {}})
        assert reason is not None
        assert "not configured" in reason.lower()

    @pytest.mark.parametrize(
        "adapter,resolver,legacy_config",
        [
            (
                "databricks_metric_views",
                "connectors.databricks.semantic_layer.resolve_databricks_settings",
                "data_source.databricks",
            ),
            (
                "snowflake_semantic",
                "connectors.snowflake.settings.resolve_snowflake_settings",
                "data_source.snowflake",
            ),
        ],
    )
    def test_the_reason_names_both_places_a_connector_is_configured(
        self, monkeypatch, adapter, resolver, legacy_config
    ):
        """Both resolvers are ROW-FIRST: the `source_connections` row the
        /admin/data-sources wizard writes, with the `data_source.*` yaml as
        the legacy fallback. A reason naming only the yaml sends an admin who
        configured the connector through the wizard off to edit a file that
        was never the source of truth for them.
        """
        from src.semantic.adapters import unconfigured_reason

        monkeypatch.setattr(resolver, lambda *a, **k: None)
        reason = unconfigured_reason({"adapter": adapter, "config": {}}) or ""
        assert "Admin → Data sources" in reason
        assert legacy_config in reason
