"""``seeded_app_both`` shares one app per session; ``seeded_app_both_fresh`` owns one."""

from __future__ import annotations

import pytest


def test_the_shared_client_refuses_to_run_the_lifespan(seeded_app_both):
    with pytest.raises(RuntimeError, match="seeded_app_both_fresh"), seeded_app_both["client"]:
        pass


def test_the_fresh_client_runs_the_lifespan(seeded_app_both_fresh):
    with seeded_app_both_fresh["client"] as client:
        assert client.get("/api/health").status_code == 200
