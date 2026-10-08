from __future__ import annotations

import sys

from app import kai_e2b_key


def _get() -> int:
    try:
        value = kai_e2b_key.read()
    except Exception:
        print("kai_e2b_key: could not read the vault", file=sys.stderr)
        return 1
    if not value:
        try:
            stored = kai_e2b_key.has_value()
        except Exception:
            print("kai_e2b_key: could not read the vault", file=sys.stderr)
            return 1
        if stored:
            print("kai_e2b_key: the stored key cannot be decrypted (vault key changed?)", file=sys.stderr)
            return 1
        return 3
    sys.stdout.write(value)
    return 0


def _set() -> int:
    try:
        kai_e2b_key.store(sys.stdin.read())
    except kai_e2b_key.InvalidE2bKey as exc:
        print(f"kai_e2b_key: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"kai_e2b_key: could not store the key ({type(exc).__name__})", file=sys.stderr)
        return 1
    print(
        "kai_e2b_key: stored; run sudo /opt/agnes/scripts/ops/agnes-kai-e2b-key-sync.sh apply to hand it to the engine",
        file=sys.stderr,
    )
    return 0


def _domain() -> int:
    try:
        value = kai_e2b_key.read_domain_strict()
    except kai_e2b_key.InvalidE2bDomain as exc:
        print(f"kai_e2b_key: {exc}", file=sys.stderr)
        return 1
    except Exception:
        print("kai_e2b_key: could not read the instance config", file=sys.stderr)
        return 1
    if not value:
        return 3
    sys.stdout.write(value)
    return 0


def main(argv: list[str]) -> int:
    commands = {"get": _get, "set": _set, "domain": _domain}
    if len(argv) != 1 or argv[0] not in commands:
        print("usage: python -m scripts.kai_e2b_key get|set|domain", file=sys.stderr)
        return 64
    return commands[argv[0]]()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
