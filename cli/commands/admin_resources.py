from __future__ import annotations

import json

import typer

from cli.client import api_get, error_detail
from cli.commands.doctor import _human_bytes

_TOP_SOURCES = 5


def _pct(ratio) -> str:
    return f"{ratio * 100:.1f}%" if isinstance(ratio, (int, float)) else "?"


def _disk_lines(label: str, disk: dict | None) -> list[str]:
    if not disk:
        return [f"{label}: not available"]
    return [
        f"{label}: {_human_bytes(disk.get('used_bytes'))} used of {_human_bytes(disk.get('total_bytes'))}, "
        f"{_human_bytes(disk.get('free_bytes'))} free ({_pct(disk.get('free_ratio'))})  [{disk.get('path')}]"
    ]


def _count(value) -> str:
    return "?" if value is None else f"{value:g}" if isinstance(value, float) else str(value)


def render(data: dict) -> list[str]:
    disk = data.get("disk") or {}
    lines = ["Data disk"]
    lines += ["  " + line for line in _disk_lines("data", disk.get("data"))]
    if disk.get("state"):
        lines += ["  " + line for line in _disk_lines("state", disk["state"])]
    if disk.get("status") in ("warning", "critical"):
        lines.append(
            "  Low disk space: ask whoever runs Agnes to grow the data disk, or unregister tables you no longer need."
        )
    extracts = data.get("extracts") or {}
    lines += ["", f"Synced extracts: {_human_bytes(extracts.get('total_bytes'))}"]
    for source in (extracts.get("sources") or [])[:_TOP_SOURCES]:
        lines.append(f"  {source['source']}: {_human_bytes(source['bytes'])} in {source['files']} files")
    memory = data.get("memory") or {}
    lines += [
        "",
        "Memory",
        f"  host: {_human_bytes(memory.get('available_bytes'))} available of {_human_bytes(memory.get('total_bytes'))}",
        f"  container: {_human_bytes(memory.get('used_bytes'))} used, "
        f"limit {_human_bytes(memory.get('limit_bytes')) if memory.get('limit_bytes') is not None else 'none'}",
    ]
    cpu = data.get("cpu") or {}
    quota = cpu.get("quota_cores")
    lines += [
        "",
        "CPU",
        f"  logical cores: {_count(cpu.get('logical_count'))}, "
        f"container quota: {_count(quota) + ' cores' if quota is not None else 'none'}",
        f"  load average (1/5/15 min): {_count(cpu.get('load_1m'))} / {_count(cpu.get('load_5m'))} / "
        f"{_count(cpu.get('load_15m'))}",
    ]
    return lines


def resources(
    json_out: bool = typer.Option(False, "--json", help="Emit the raw JSON instead of a summary."),
):
    """Show the server's data disk, synced extracts size, memory and CPU."""
    try:
        resp = api_get("/api/admin/dashboard/resources")
    except Exception as e:
        typer.echo(f"[err] cannot reach server: {e}", err=True)
        raise typer.Exit(1)
    if resp.status_code == 401:
        typer.echo("[err] authentication required — run `agnes auth login` or import a PAT", err=True)
        raise typer.Exit(1)
    if resp.status_code == 403:
        typer.echo("[err] admin only", err=True)
        raise typer.Exit(1)
    if resp.status_code == 404:
        typer.echo("[err] server resources are not enabled on this instance", err=True)
        raise typer.Exit(1)
    if resp.status_code >= 400:
        typer.echo(f"[err] server returned {resp.status_code}: {error_detail(resp)}", err=True)
        raise typer.Exit(1)
    data = resp.json()
    if json_out:
        typer.echo(json.dumps(data, indent=2))
        return
    for line in render(data):
        typer.echo(line)
