"""The ``artifacts-usage-telemetry-flush`` and ``artifacts-usage-daily``
enqueue rows and worker kinds (spec 2026-09-26 §2 "Pipeline")."""

from __future__ import annotations

import pytest

_FLUSH = "artifacts-usage-telemetry-flush"
_DAILY = "artifacts-usage-daily"


@pytest.mark.parametrize("kind", [_FLUSH, _DAILY])
def test_kinds_registered_on_the_light_lane(kind):
    from app.worker.kinds import register_all_kinds
    from app.worker.registry import JOB_KINDS, LIGHT_LANE

    register_all_kinds()
    assert JOB_KINDS[kind].lane == LIGHT_LANE
