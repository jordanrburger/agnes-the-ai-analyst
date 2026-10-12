"""Postgres fixtures for the Artifacts service tests.

Every ``artifacts*`` table is Postgres-only (A3 PG-first ratchet), so the
service tests need the ``pg_engine`` fixture that lives in
``tests/db_pg/conftest.py``. A non-top-level ``pytest_plugins`` is an error
in modern pytest, so the fixtures are re-exported by import instead — the
session-scoped chain (``pg_backend`` -> ``_pg_url`` -> ``_pg_engine_session``)
has to come along or ``pg_engine`` cannot resolve.
"""

from __future__ import annotations

import app.api.query  # noqa: F401
from tests.db_pg.conftest import (  # noqa: F401  (re-exported as fixtures)
    _pg_engine_session,
    _pg_url,
    pg_backend,
    pg_engine,
)
