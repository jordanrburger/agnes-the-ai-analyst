"""The migration UI's "not yet available" set must equal the API's 501 set.

`/admin/database` is opened by an operator on a Postgres-backed instance —
`side_car`, `cloud` or `duckdb_quack` — and `duckdb` is an allowed transition
from every one of them (`src/db_state_machine.py`). The endpoint refuses it
with 501 alongside `duckdb_quack`, but the page only disabled the latter, so
the operator saw an ENABLED button labelled with the raw enum (`Migrate to
duckdb`), confirmed an irreversible-cutover warning, and got a 501.

Comparing the two sets rather than asserting a literal is what keeps this
honest when reverse-to-DuckDB support actually lands: the test then fails on
whichever side was not updated.
"""

from __future__ import annotations

import re
from pathlib import Path

_API = Path("app/api/db_state.py")
_TS = Path("web/src/features/admin-database/transitions.ts")


def _api_501_targets() -> set[str]:
    src = _API.read_text()
    m = re.search(r"if payload\.target in \(([^)]*)\):", src)
    assert m, "the 501 guard in app/api/db_state.py changed shape"
    return set(re.findall(r'"([^"]+)"', m.group(1)))


def _react_disabled_targets() -> set[str]:
    src = _TS.read_text()
    body = src[src.index("export function isNotYetSupported(target: string): boolean {") :]
    body = body[: body.index("\n}")]
    return set(re.findall(r"'([^']+)'", body))


def test_react_page_disables_every_target_the_endpoint_501s():
    api, ui = _api_501_targets(), _react_disabled_targets()
    assert ui == api, f"React page disables {sorted(ui)} but the endpoint 501s {sorted(api)}"
