from __future__ import annotations

import inspect

import pytest

from app.api.connectors import get_params
from app.web.router import how_it_works_page


@pytest.mark.parametrize("endpoint", [how_it_works_page, get_params], ids=lambda f: f.__name__)
def test_filesystem_walking_route_is_sync_so_it_runs_off_the_event_loop(endpoint):
    assert not inspect.iscoroutinefunction(endpoint)
