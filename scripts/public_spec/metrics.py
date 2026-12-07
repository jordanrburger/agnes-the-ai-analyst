from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import logging
import subprocess
import sys
import unicodedata
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

NON_DATA_CONNECTORS = {"internal", "llm"}

AUTOMATION_NAMES = {
    "claude",
    "fabro",
    "agnes",
    "probe",
    "test",
    "demo",
    "x",
    "hermes runtime",
    "keboola development runtime",
    "agnes-simple-bug-fixes",
    "agnes-factory",
}

AUTOMATION_EMAILS = {
    "noreply@anthropic.com",
    "noreply@fabro.sh",
    "noreply@keboola.com",
    "x@x",
}


def git(*args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(REPO), *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def main_ref() -> str:
    try:
        git("rev-parse", "--verify", "--quiet", "origin/main")
        return "origin/main"
    except subprocess.CalledProcessError:
        return "HEAD"


def count_rest_operations() -> int:
    from fastapi.routing import APIRoute

    from app.main import app

    operations = {
        (method, route.path)
        for route in app.routes
        if isinstance(route, APIRoute)
        for method in route.methods
        if method not in {"HEAD", "OPTIONS"}
    }
    return sum(1 for _, path in operations if path.startswith("/api/"))


def count_mcp_tools() -> int:
    from app.api import mcp_http
    from app.api.mcp.foundation_tools import RETIRED_TOOL_NAMES

    names = {tool.name for tool in asyncio.run(mcp_http.mcp.list_tools())}
    return len(names - set(RETIRED_TOOL_NAMES))


def count_cli_commands() -> int:
    import click
    import typer

    from cli.main import app

    def walk(command: click.Command) -> int:
        if isinstance(command, click.Group):
            return sum(walk(sub) for sub in command.commands.values() if not getattr(sub, "hidden", False))
        return 1

    return walk(typer.main.get_command(app))


def count_connectors() -> int:
    root = REPO / "connectors"
    return sum(
        1
        for entry in root.iterdir()
        if entry.is_dir() and (entry / "__init__.py").exists() and entry.name not in NON_DATA_CONNECTORS
    )


def count_react_pages() -> int:
    return sum(1 for p in (REPO / "web" / "pages").glob("*.json") if not p.name.startswith("_"))


def count_user_doc_pages() -> int:
    return sum(1 for _ in (REPO / "app" / "user_docs").glob("*.md"))


def tracked_files() -> list[str]:
    return git("ls-files").splitlines()


def count_test_files(files: list[str]) -> dict[str, int]:
    python = sum(1 for f in files if f.endswith(".py") and (Path(f).name.startswith("test_") or f.endswith("_test.py")))
    web = sum(1 for f in files if f.endswith((".test.ts", ".test.tsx", ".spec.ts", ".spec.tsx", ".test.js")))
    native = sum(1 for f in files if f.endswith(".swift") and ("/Tests/" in f or "/Test/" in f))
    return {"python": python, "web": web, "native": native, "total": python + web + native}


def count_formal_models(files: list[str]) -> int:
    return sum(1 for f in files if f.startswith("formal/") and f.endswith(".tla"))


def months_in_development(ref: str) -> tuple[int, str]:
    first = git("log", "--reverse", "--format=%cs", ref).splitlines()[0]
    last = git("log", "-1", "--format=%cs", ref).strip()
    start = dt.date.fromisoformat(first)
    end = dt.date.fromisoformat(last)
    months = (end.year - start.year) * 12 + (end.month - start.month)
    if end.day < start.day:
        months -= 1
    return months, first[:7]


def count_commits(ref: str) -> int:
    return int(git("rev-list", "--count", ref).strip())


def merged_prs(ref: str, days: int) -> int:
    subjects = git("log", ref, "--first-parent", f"--since={days}.days", "--format=%s").splitlines()
    return sum(1 for s in subjects if s.startswith("Merge pull request #"))


def fold(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text)
    return "".join(c for c in normalized if not unicodedata.combining(c)).lower().replace(" ", "")


def is_automation(name: str, email: str) -> bool:
    lowered_name = name.strip().lower()
    lowered_email = email.strip().lower()
    return (
        "[bot]" in lowered_name
        or "[bot]" in lowered_email
        or lowered_name in AUTOMATION_NAMES
        or lowered_email in AUTOMATION_EMAILS
        or lowered_email.endswith("@example.com")
        or lowered_email.endswith("@localhost")
    )


def active_contributors(ref: str, days: int) -> int:
    parent: dict[str, str] = {}

    def find(key: str) -> str:
        parent.setdefault(key, key)
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    def union(a: str, b: str) -> None:
        parent[find(a)] = find(b)

    for line in git("log", ref, f"--since={days}.days", "--format=%aN|%aE").splitlines():
        name, _, email = line.partition("|")
        if is_automation(name, email):
            continue
        name_key = "n:" + fold(name)
        email_key = "e:" + email.strip().lower()
        login = email.split("@")[0].split("+")[-1] if email.endswith("users.noreply.github.com") else ""
        union(name_key, email_key)
        if login:
            union(name_key, "n:" + fold(login))
    return len({find(k) for k in parent})


def tag_dates(prefix: str) -> list[dt.datetime]:
    out = git("for-each-ref", f"refs/tags/{prefix}*", "--format=%(creatordate:unix)")
    return [dt.datetime.fromtimestamp(int(x), dt.UTC) for x in out.split()]


def recent(dates: list[dt.datetime], days: int) -> int:
    cutoff = dt.datetime.now(dt.UTC) - dt.timedelta(days=days)
    return sum(1 for d in dates if d >= cutoff)


def fmt(n: int) -> str:
    return f"{n:,}"


def render(m: dict) -> str:
    rows = [
        (
            "REST API operations",
            fmt(m["rest"]),
            "Distinct HTTP operations (method and path) the server exposes under its REST API. Every product capability is reachable programmatically, not only through the web interface.",
        ),
        (
            "MCP tools",
            fmt(m["mcp"]),
            "Built-in tools an MCP client (Claude Code, Cursor, VS Code, a cloud assistant) gets from one Agnes connector, before any third-party tools an instance adds. Agents can do almost everything a person can do in the web interface, under the same access control.",
        ),
        (
            "CLI commands",
            fmt(m["cli"]),
            "Leaf commands of the command-line tool, for analysts, admins and automation. Headless and scripted operation is a first-class way to run the product.",
        ),
        (
            "Data and document connectors",
            fmt(m["connectors"]),
            "Built-in source connectors for warehouses, lakehouses, issue trackers, document systems and MCP servers. Each one feeds the same governed catalog, so access rules and audit apply to all of them alike.",
        ),
        (
            "Web application pages",
            fmt(m["pages"]),
            "Distinct pages of the web application, each built from a shared set of page archetypes so pages of one kind look and behave alike.",
        ),
        (
            "User documentation pages",
            fmt(m["docs"]),
            "End-user and admin guide pages shipped inside every instance and kept in step with the product in the same change that alters behaviour.",
        ),
        (
            "Automated test files",
            fmt(m["tests"]["total"]),
            f"Test files across the server ({fmt(m['tests']['python'])}), the web application ({fmt(m['tests']['web'])}) and the native clients ({fmt(m['tests']['native'])}). Server and web application tests run automatically on proposed changes before they merge; native-client tests run automatically when native-client code changes.",
        ),
        (
            "Formal models",
            fmt(m["formal"]),
            "Formal specifications of concurrency- and safety-critical protocols (agent runs, sharing, approvals, payments), model-checked in addition to tests.",
        ),
        (
            "Months in development",
            fmt(m["months"]),
            f"Time since the first commit ({m['since']}). The product has been built continuously, not assembled for a launch.",
        ),
        (
            "Commits on the main line",
            fmt(m["commits"]),
            "Total commits reachable from the main line. Indicates the volume of reviewed change behind the current product.",
        ),
        (
            "Merged pull requests, last 30 days",
            fmt(m["prs30"]),
            "Changes that passed review and automated tests and were merged in the last 30 days. Shows the pace of active development.",
        ),
        (
            "Active contributors, last 90 days",
            fmt(m["contributors"]),
            "Distinct people who authored changes in the last 90 days, with automation accounts and duplicate identities removed. The product does not depend on one or two individuals.",
        ),
        (
            "Versioned releases, last 90 days",
            fmt(m["releases90"]),
            f"Numbered releases cut in the last 90 days, about {m['releases_per_week']} per week. Self-hosted operators get a steady stream of small, documented upgrades.",
        ),
        (
            "Main-line builds, last 30 days",
            fmt(m["builds30"]),
            "Container images built from the main line in the last 30 days, each one tested automatically after it is published, with an automatic return to the previous good build when that test fails.",
        ),
    ]
    lines = [
        "# Scale and maturity in numbers",
        "",
        f"Measured on {m['as_of']} from the product's source tree and version history by an automated script.",
        "The numbers describe size and pace only; they do not reveal how the product is built.",
        "",
        "| Metric | Value |",
        "|---|---|",
    ]
    lines += [f"| {name} | {value} |" for name, value, _ in rows]
    lines += ["", "## What each number means", ""]
    lines += [f"- **{name}.** {meaning}" for name, _, meaning in rows]
    lines += [
        "",
        "## How the numbers are counted",
        "",
        "- Interface counts (REST, MCP, CLI) are read from the running application's own registries, not estimated from files. Retired tool names kept only for backward compatibility are excluded.",
        "- Connectors count data and document sources only, not the product's internal telemetry or language-model clients.",
        "- History counts use the main line only; side branches and experiments are excluded.",
        "",
    ]
    return "\n".join(lines)


def collect() -> dict:
    ref = main_ref()
    files = tracked_files()
    months, since = months_in_development(ref)
    releases90 = recent(tag_dates("v"), 90)
    return {
        "rest": count_rest_operations(),
        "mcp": count_mcp_tools(),
        "cli": count_cli_commands(),
        "connectors": count_connectors(),
        "pages": count_react_pages(),
        "docs": count_user_doc_pages(),
        "tests": count_test_files(files),
        "formal": count_formal_models(files),
        "months": months,
        "since": since,
        "commits": count_commits(ref),
        "prs30": merged_prs(ref, 30),
        "contributors": active_contributors(ref, 90),
        "releases90": releases90,
        "releases_per_week": round(releases90 / (90 / 7), 1),
        "builds30": recent(tag_dates("stable-"), 30),
        "as_of": dt.datetime.now(dt.timezone.utc).date().isoformat(),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Write evidence/scale.md for the public specification repository.")
    parser.add_argument("target", type=Path, help="Root of the public specification repository")
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    sys.path.insert(0, str(REPO))
    metrics = collect()
    out = args.target / "evidence" / "scale.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(metrics), encoding="utf-8")
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
