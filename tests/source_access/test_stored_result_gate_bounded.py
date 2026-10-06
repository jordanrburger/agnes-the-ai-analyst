from __future__ import annotations

import gc
import weakref

from src.source_access import stored_results
from src.source_access.modes import ConnectionView, EnforcementSnapshot, ModeResolver

ROWS = (
    {
        "id": "bq.fin.ue",
        "name": "ue",
        "source_type": "bigquery",
        "bucket": "fin",
        "source_table": "ue_src",
        "query_mode": "remote",
        "enforcement_mode": "passthrough",
    },
    {
        "id": "bq.ops.mat",
        "name": "mat",
        "source_type": "bigquery",
        "bucket": "ops",
        "source_table": "mat",
        "query_mode": "materialized",
        "enforcement_mode": "service",
    },
)


def test_five_hundred_requests_leave_no_stored_result_gate_alive(monkeypatch):
    from app.api.sync import _bigquery_stored_marks

    live: weakref.WeakSet = weakref.WeakSet()
    original_init = stored_results.StoredResultGate.__init__

    def _tracked_init(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        live.add(self)

    monkeypatch.setattr(stored_results.StoredResultGate, "__init__", _tracked_init)
    monkeypatch.setattr(
        stored_results,
        "materialized_record",
        lambda table_id: [["prj", "ops", "svc_src"]],
    )

    for _ in range(500):
        snapshot = EnforcementSnapshot(
            ROWS, ConnectionView(by_id={}, default=None), default_project="prj"
        )
        resolver = ModeResolver(snapshot)
        assert stored_results.materialized_withheld(ROWS[1], resolver=resolver) is False
        assert _bigquery_stored_marks(list(ROWS), None, resolver)[0] == [
            "bq.fin.ue",
            "ue",
        ]

    del snapshot, resolver
    gc.collect()

    assert len(live) == 0
    assert not hasattr(stored_results, "_GATES")
