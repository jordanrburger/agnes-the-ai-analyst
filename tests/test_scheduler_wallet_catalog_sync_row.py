from __future__ import annotations

_ROW = "wallet-catalog-sync"


def test_kind_is_registered_on_the_light_lane_without_retry():
    from app.worker.kinds import register_all_kinds
    from app.worker.registry import JOB_KINDS, LIGHT_LANE

    register_all_kinds()
    assert JOB_KINDS[_ROW].lane == LIGHT_LANE
    assert JOB_KINDS[_ROW].retry_in_seconds is None
