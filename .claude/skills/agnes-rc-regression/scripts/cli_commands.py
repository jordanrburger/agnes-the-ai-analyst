import argparse
import json
from pathlib import Path

import typer.main

from cli.main import app


def walk(command, prefix: list[str], names: list[str]) -> None:
    subcommands = getattr(command, "commands", None)
    if subcommands:
        if prefix and getattr(command, "invoke_without_command", False):
            names.append(" ".join(prefix))
        for name, sub in sorted(subcommands.items()):
            if not getattr(sub, "hidden", False):
                walk(sub, prefix + [name], names)
    elif prefix:
        names.append(" ".join(prefix))


def main() -> None:
    parser = argparse.ArgumentParser(
        description="List every visible `agnes` CLI command of the checkout on PYTHONPATH (run with PYTHONPATH=$RUN/src, "
        "never against the installed CLI, which may be another release)."
    )
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    names: list[str] = []
    walk(typer.main.get_command(app), [], names)
    args.out.write_text(json.dumps(names, indent=1))
    print(len(names), "commands")


if __name__ == "__main__":
    main()
