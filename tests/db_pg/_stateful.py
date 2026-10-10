from __future__ import annotations

import os

from hypothesis import HealthCheck, settings

STATEFUL_SETTINGS = settings(
    max_examples=int(os.environ.get("AGNES_STATEFUL_EXAMPLES", "25")),
    stateful_step_count=int(os.environ.get("AGNES_STATEFUL_STEPS", "20")),
    deadline=None,
    database=None,
    derandomize=bool(os.environ.get("CI")),
    suppress_health_check=list(HealthCheck),
)
