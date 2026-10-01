#!/usr/bin/env python3
"""Fail a workflow step, naming every missing repository secret and variable at once.

The workflow passes each value through the environment under its own name, so this script
never sees a value on its command line and never prints one: it answers only whether each
name is set (and, for a URL variable, whether it is an https:// URL).
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Mapping, Sequence

EXIT_OK = 0
EXIT_MISSING = 1


def problems(
    env: Mapping[str, str],
    *,
    secrets: Sequence[str],
    variables: Sequence[str],
    https_variables: Sequence[str],
) -> list[str]:
    found: list[str] = []
    for name in secrets:
        if not env.get(name, "").strip():
            found.append(f"the repository secret {name} is not set")
    for name in [*variables, *https_variables]:
        if not env.get(name, "").strip():
            found.append(f"the repository variable {name} is not set")
    for name in https_variables:
        value = env.get(name, "").strip()
        if value and not value.startswith("https://"):
            found.append(f"the repository variable {name} must be an https:// URL")
    return found


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Exit 1 with one ::error:: line per missing repository secret or variable. Each name is "
            "read from the environment variable of the same name; values are never printed."
        )
    )
    parser.add_argument("--secret", action="append", default=[], help="a secret that must be set")
    parser.add_argument("--var", action="append", default=[], help="a variable that must be set")
    parser.add_argument(
        "--https-var", action="append", default=[], help="a variable that must be set to an https:// URL"
    )
    parser.add_argument("--purpose", required=True, help="what needs them, for the error message")
    args = parser.parse_args(argv)
    found = problems(os.environ, secrets=args.secret, variables=args.var, https_variables=args.https_var)
    for problem in found:
        print(f"::error::{problem}; {args.purpose} needs it")
    return EXIT_MISSING if found else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
