from __future__ import annotations

import typer


def require_local_state() -> None:
    from src.db import _get_state_dir
    from src.repositories import use_pg

    if use_pg():
        return
    db_path = _get_state_dir() / "system.duckdb"
    if db_path.is_file():
        return
    typer.echo(
        "This command works directly on the Agnes database of this machine, and there is none here: "
        f"no Postgres is configured and {db_path.absolute()} does not exist. Nothing was read or changed.\n"
        "Run it on the Agnes server (for example `docker compose exec app agnes admin ...`), "
        "or set DATA_DIR to the instance's data directory.",
        err=True,
    )
    raise typer.Exit(1)
