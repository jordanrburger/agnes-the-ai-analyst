"""H8-NEW — __rollback + failed-migration branch preserve SOURCE_URL on
instance.yaml revert."""
from __future__ import annotations

from pathlib import Path


def test_every_source_backend_revert_passes_source_url() -> None:
    """H8-NEW (generalized) — EVERY `write_instance_yaml "$SOURCE_BACKEND"`
    call in the script must also pass SOURCE_URL as the 2nd arg.

    There are two such call sites:
      1. __rollback (ERR-trap path, recovers from heredoc crash mid-migration)
      2. The `else` branch on FINAL_STATUS != "success" (migrator reported
         non-success — orderly post-migrator rollback)

    Both reach the same B4-class outage class without the URL: a
    cloud → side_car failure rewinds instance.yaml to backend=cloud but
    drops the url, and the next app boot crashes with "Postgres URL unset".

    This generalized assertion is forward-compatible: any future
    write_instance_yaml call that reverts to SOURCE_BACKEND will be
    forced to also pass SOURCE_URL.
    """
    script = Path("scripts/ops/agnes-state-applier.sh").read_text()
    # Find every line that calls write_instance_yaml with $SOURCE_BACKEND.
    # Strip comments — `#` style comments may legitimately mention the
    # earlier signature inside a docstring.
    offending: list[str] = []
    revert_lines: list[str] = []
    for raw in script.splitlines():
        stripped = raw.lstrip()
        if stripped.startswith("#"):
            continue
        if "write_instance_yaml" not in raw or "$SOURCE_BACKEND" not in raw:
            continue
        revert_lines.append(raw)
        if "SOURCE_URL" not in raw:
            offending.append(raw)
    # Sanity: we expect at least two such revert sites in the post-fix script.
    assert len(revert_lines) >= 2, (
        "expected >=2 `write_instance_yaml \"$SOURCE_BACKEND\"` revert sites; "
        f"found {len(revert_lines)}:\n  " + "\n  ".join(revert_lines)
    )
    assert not offending, (
        "H8-NEW: every `write_instance_yaml \"$SOURCE_BACKEND\"` call must "
        "also pass SOURCE_URL; without the URL, cloud-source rollback wipes "
        "the url and the next boot crashes with 'Postgres URL unset'. "
        "Offending lines:\n  " + "\n  ".join(offending)
    )
