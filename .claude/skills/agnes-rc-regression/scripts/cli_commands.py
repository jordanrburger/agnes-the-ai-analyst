import argparse
import json
from pathlib import Path

import click
import typer.main

from cli.main import app


def options_of(command: click.Command) -> list[str]:
    flags: list[str] = []
    for param in command.params:
        if getattr(param, "param_type_name", None) == "option":
            flags += [*param.opts, *param.secondary_opts]
    return sorted(set(flags) - {"--help"})


def walk(command: click.Command, prefix: list[str], hidden: bool, rows: list[dict]) -> None:
    subcommands = getattr(command, "commands", None)
    entry = {"name": " ".join(prefix), "options": options_of(command), "hidden": hidden}
    if subcommands:
        if prefix and (getattr(command, "invoke_without_command", False) or entry["options"]):
            rows.append(entry)
        for name, sub in sorted(subcommands.items()):
            walk(sub, prefix + [name], hidden or bool(getattr(sub, "hidden", False)), rows)
    elif prefix:
        rows.append(entry)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="List every `agnes` CLI command of the checkout on PYTHONPATH, hidden ones included, with its "
        "options (run with PYTHONPATH=$RUN/src, never against the installed CLI, which may be another release)."
    )
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    root = typer.main.get_command(app)
    rows: list[dict] = [{"name": "", "options": options_of(root), "hidden": False}]
    walk(root, [], False, rows)
    args.out.write_text(json.dumps(rows, indent=1))
    print(len(rows), "commands,", sum(len(r["options"]) for r in rows), "options")


if __name__ == "__main__":
    main()
