import argparse
import csv
import json
import re
from collections import Counter
from pathlib import Path

API_PREFIXES = ("/api", "/auth", "/cli", "/.well-known")
FIELDS = ["id", "surface", "item", "owner", "source", "note"]

API_OWNERS = [
    (r"^/(auth|api/auth|login|logout|api/mcp-connect|api/me/tokens|api/oauth|oauth|\.well-known)", "C3"),
    (r"^/api/admin/(server-config|switches|features|flags)", "C7"),
    (
        (
            r"^/api/(query|catalog|data|tables|snapshot|snapshots|sync|manifest|packages|data-packages|data_packages"
            r"|collections|cli|schema|describe|stack|upload|ingest)"
        ),
        "C6",
    ),
    (r"^/cli", "C6"),
    (r"^/api/(jobs|admin/jobs|worker|leases|queue)", "C5"),
    (r"^/api/(chat|v1/agents|agents|sessions|voice|broker|approvals|drafts|schedules|triggers|agent)", "C4"),
    (r"^/api/admin/(agents|chat|sessions|session-analysis|broker)", "C4"),
    (r"^/api/admin/", "C2"),
    (r"^/api/(users|groups|grants|access|resource)", "C2"),
]
MCP_OWNERS = [
    (r"query|catalog|table|schema|snapshot|metric|describe|sql|data_package|sample", "C6"),
    (r"agent|chat|delegate|schedule|session", "C4"),
    (r"fact_|admin|grant|group|user|access", "C2"),
]
CLI_OWNERS = {
    "auth": "C3",
    "agent": "C4",
    "chat": "C4",
    "self-upgrade": "C6",
    "self-update": "C6",
    "update": "C6",
    "onboard": "C6",
}
CLI_DATA_COMMANDS = [
    "admin",
    "query",
    "catalog",
    "snapshot",
    "pull",
    "push",
    "schema",
    "describe",
    "stack",
    "sync",
    "metrics",
]
FALLBACK = "C8"
POST_COLLECTION_OWNER = "C5"
PAGE_OWNER = "C1"
FLAG_OWNER = "C7"
CLI_ROOT_OWNER = "C6"
CLI_DATA_OWNER = "C6"
OWNER_RULES_VERSION = 1


def owner_rules() -> dict:
    return {
        "version": OWNER_RULES_VERSION,
        "fallback": FALLBACK,
        "page": PAGE_OWNER,
        "flag": FLAG_OWNER,
        "api": {
            "prefixes": list(API_PREFIXES),
            "non_prefixed_owner": PAGE_OWNER,
            "rules": [{"pattern": pattern, "owner": owner} for pattern, owner in API_OWNERS],
            "unmatched_post": {
                "owner": POST_COLLECTION_OWNER,
                "applies_to": "openapi routes only",
                "unless_path_ends_with": "}",
            },
        },
        "mcp": {"rules": [{"pattern": pattern, "owner": owner} for pattern, owner in MCP_OWNERS]},
        "cli": {
            "root_owner": CLI_ROOT_OWNER,
            "first_word": {**CLI_OWNERS, **{name: CLI_DATA_OWNER for name in CLI_DATA_COMMANDS if name not in CLI_OWNERS}},
        },
    }


def owner_of(rules: list[tuple[str, str]], text: str, fallback: str) -> str:
    return next((owner for pattern, owner in rules if re.search(pattern, text)), fallback)


def pages(src: Path):
    for path in sorted((src / "web" / "pages").glob("*.json")):
        record = json.loads(path.read_text())
        if record.get("path"):
            flags = ",".join(k for k in ("spa", "legacy", "guard", "admin") if (record.get("route") or {}).get(k))
            yield {
                "id": f"PAGE-{path.stem}",
                "surface": "page",
                "item": record["path"],
                "owner": PAGE_OWNER,
                "source": "web/pages",
                "note": flags,
            }


def api_routes(live: Path):
    spec = json.loads((live / "openapi.json").read_text())
    for path, operations in sorted(spec.get("paths", {}).items()):
        for method in sorted(operations):
            if method.upper() not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
                continue
            if not path.startswith(API_PREFIXES):
                owner = PAGE_OWNER
            else:
                owner = owner_of(API_OWNERS, path, FALLBACK)
                if owner == FALLBACK and method == "post" and not path.rstrip("/").endswith("}"):
                    owner = POST_COLLECTION_OWNER
            yield {
                "id": f"API-{method.upper()}-{path}",
                "surface": "api",
                "item": f"{method.upper()} {path}",
                "owner": owner,
                "source": "openapi",
                "note": "",
            }


def hidden_routes(live: Path, known_ids: set[str]):
    source = live / "app_routes.json"
    if not source.is_file():
        raise SystemExit(f"{source} missing: run app_routes.py first")
    seen = set()
    for route in json.loads(source.read_text()):
        method, path = route["method"], route["path"]
        if (method, path) in seen or f"API-{method}-{path}" in known_ids:
            continue
        seen.add((method, path))
        owner = owner_of(API_OWNERS, path, FALLBACK) if path.startswith(API_PREFIXES) else PAGE_OWNER
        yield {
            "id": f"API-{method}-{path}",
            "surface": "ws" if route["kind"] == "ws" else "api",
            "item": f"{method} {path}",
            "owner": owner,
            "source": "app routes",
            "note": route["kind"],
        }


def mcp_tools(live: Path):
    listed = json.loads((live / "mcp_tools.json").read_text())
    names = {tool["name"] for tool in listed}
    registered_file = live / "mcp_registered.json"
    if not registered_file.is_file():
        raise SystemExit(f"{registered_file} missing: run app_routes.py with --mcp-out first")
    hidden = sorted(set(json.loads(registered_file.read_text())) - names)
    for name in hidden:
        yield {
            "id": f"MCP-{name}",
            "surface": "mcp",
            "item": name,
            "owner": owner_of(MCP_OWNERS, name, FALLBACK),
            "source": "registered",
            "note": "hidden from tools/list on the RC",
        }
    for tool in listed:
        yield {
            "id": f"MCP-{tool['name']}",
            "surface": "mcp",
            "item": tool["name"],
            "owner": owner_of(MCP_OWNERS, tool["name"], FALLBACK),
            "source": "tools/list",
            "note": "",
        }


def cli_commands(live: Path):
    for command in json.loads((live / "cli_commands.json").read_text()):
        name = command["name"]
        first = name.split(" ")[0]
        owner = CLI_OWNERS.get(first, CLI_DATA_OWNER if first in CLI_DATA_COMMANDS else FALLBACK)
        notes = (["hidden"] if command["hidden"] else []) + (
            ["options: " + " ".join(command["options"])] if command["options"] else []
        )
        yield {
            "id": f"CLI-{name.replace(' ', '.')}" if name else "CLI-root",
            "surface": "cli",
            "item": f"agnes {name}".strip(),
            "owner": owner if name else CLI_ROOT_OWNER,
            "source": "cli",
            "note": "; ".join(notes),
        }


def flags(config: Path):
    for flag in json.loads(config.read_text())["feature_flags"]:
        yield {
            "id": f"FLAG-{flag['name']}",
            "surface": "flag",
            "item": f"{flag['name']}={flag.get('value_label') if flag.get('value_label') is not None else flag['effective']}",
            "owner": FLAG_OWNER,
            "source": "server-config",
            "note": flag.get("source", ""),
        }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build $RUN/coverage/coverage.csv: every page, API route, MCP tool, CLI command and feature flag "
        "of the RC, each with an owning charter."
    )
    parser.add_argument("--run-dir", required=True, type=Path)
    parser.add_argument(
        "--owner-rules-out",
        type=Path,
        help="where to write the owner rules as JSON (default: $RUN/coverage/owner_rules.json, written on every run)",
    )
    args = parser.parse_args()
    run = args.run_dir
    live = run / "coverage" / "live"
    shown = list(api_routes(live))
    rows = [
        *pages(run / "src"),
        *shown,
        *hidden_routes(live, {r["id"] for r in shown}),
        *mcp_tools(live),
        *cli_commands(live),
        *flags(run / "baseline" / "server-config.before.json"),
    ]
    out = run / "coverage" / "coverage.csv"
    with out.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    rules_out = args.owner_rules_out or run / "coverage" / "owner_rules.json"
    rules_out.write_text(json.dumps(owner_rules(), indent=1) + "\n")
    print(
        len(rows),
        "rows",
        dict(sorted(Counter(r["owner"] for r in rows).items())),
        dict(Counter(r["surface"] for r in rows)),
    )


if __name__ == "__main__":
    main()
