from __future__ import annotations

import pytest


@pytest.mark.parametrize("factory", ["source_user_credentials_repo", "source_oauth_flows_repo"])
def test_factories_fail_typed_on_a_duckdb_instance(factory):
    import src.repositories as repos
    from src.repository_errors import RequiresPostgresBackend

    with pytest.raises(RequiresPostgresBackend):
        getattr(repos, factory)()
