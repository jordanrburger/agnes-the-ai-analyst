"""`agnes disk-info` — show snapshot dir disk usage (spec §4.3)."""

import json as json_lib
import os
from pathlib import Path
import typer

disk_info_app = typer.Typer(help="Show snapshot disk usage")


def _local_dir() -> Path:
    from cli.lib.workspace_resolve import resolve_data_workspace

    return resolve_data_workspace() or Path.cwd().resolve()


def _format_size(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


@disk_info_app.callback(invoke_without_command=True)
def disk_info(
    ctx: typer.Context,
    json: bool = typer.Option(False, "--json"),
):
    """Show snapshots disk usage."""
    if ctx.invoked_subcommand is not None:
        return
    from cli.lib.snapshot import disk_info as _disk_info

    info = _disk_info(_local_dir(), quota_gb=int(os.environ.get("AGNES_SNAPSHOT_QUOTA_GB", "10")))
    snap_dir, used, count, free, quota_gb = (
        info["snapshots_dir"],
        info["used_bytes"],
        info["snapshot_count"],
        info["free_bytes"],
        info["quota_gb"],
    )

    if json:
        typer.echo(
            json_lib.dumps(info)
        )
        return

    typer.echo(f"Snapshots dir:    {snap_dir}")
    typer.echo(f"Used by Agnes:    {_format_size(used)} across {count} snapshots")
    typer.echo(f"Free disk:        {_format_size(free)}")
    typer.echo(f"Configured cap:   {quota_gb} GB (set AGNES_SNAPSHOT_QUOTA_GB to override)")
