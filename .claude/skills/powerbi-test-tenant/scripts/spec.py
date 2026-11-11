import datetime
import json
import os
import sys
from pathlib import Path
from typing import Any

import yaml

SPEC_PATH = Path(os.environ.get("PBI_SPEC", Path(__file__).resolve().parent.parent / "spec" / "tenant.yaml"))
PBI_HOME = Path(
    os.environ.get("PBI_HOME", Path.home() / ".local/share/agnes-powerbi" / os.environ.get("TENANT_ID", ""))
)
M_TYPES = {"int64": "Int64.Type", "string": "text", "double": "number", "date": "text"}
TMSL_TYPES = {"int64": "int64", "string": "string", "double": "double", "date": "dateTime"}


def load() -> dict[str, Any]:
    return yaml.safe_load(SPEC_PATH.read_text())


def workspaces(spec: dict) -> list[dict]:
    return spec["workspaces"]


def models(spec: dict) -> list[tuple[dict, dict]]:
    return [(ws, m) for ws in workspaces(spec) for m in ws.get("models", [])]


def model(spec: dict, name: str) -> tuple[dict, dict]:
    return next((ws, m) for ws, m in models(spec) if m["name"] == name)


def literal(v: object) -> str:
    if isinstance(v, datetime.date):
        v = v.isoformat()
    if isinstance(v, str):
        return '"' + v.replace('"', '""') + '"'
    return repr(v)


def sources() -> dict:
    return json.loads((PBI_HOME / "sources.json").read_text())


def snowflake_steps(table: str) -> list[str]:
    sf = sources()["snowflake"]
    return [
        f'Source = Snowflake.Databases({literal(sf["host"])}, {literal(sf["warehouse"])}, [Implementation = "2.0"])',
        f'Db = Source{{[Name = {literal(sf["database"])}, Kind = "Database"]}}[Data]',
        f'Schema = Db{{[Name = {literal(sf["schema"])}, Kind = "Schema"]}}[Data]',
        f'Data = Schema{{[Name = {literal(table)}, Kind = "Table"]}}[Data]',
    ]


def m_expression(t: dict) -> list[str]:
    if "snowflake" in t.get("source", {}):
        steps = snowflake_steps(t["source"]["snowflake"]) + t.get("power_query_steps", [])
        last = steps[-1].split("=", 1)[0].strip()
        return ["let", *[f"    {s}," for s in steps[:-1]], f"    {steps[-1]}", "in", f"    {last}"]
    cols = t["columns"]
    typ = ", ".join("#" + literal(name) + f" = {M_TYPES[dt]}" for name, dt in cols)
    body = ", ".join("{" + ", ".join(literal(v) for v in r) + "}" for r in t["rows"])
    steps = [f"Source = #table(type table [{typ}], {{{body}}})"]
    dates = [name for name, dt in cols if dt == "date"]
    if dates:
        conv = ", ".join("{" + literal(c) + ", type date}" for c in dates)
        steps.append(f"Typed = Table.TransformColumnTypes(Source, {{{conv}}})")
    steps += t.get("power_query_steps", [])
    last = steps[-1].split("=", 1)[0].strip()
    return ["let", *[f"    {s}," for s in steps[:-1]], f"    {steps[-1]}", "in", f"    {last}"]


def table_tmsl(t: dict) -> dict:
    return {
        "name": t["name"],
        "columns": [
            {"name": c, "dataType": TMSL_TYPES[dt], "sourceColumn": c, "summarizeBy": "none"} for c, dt in t["columns"]
        ]
        + [
            {
                "name": c["name"],
                "type": "calculated",
                "dataType": TMSL_TYPES[c["type"]],
                "expression": c["expression"],
                "summarizeBy": "none",
            }
            for c in t.get("calculated_columns", [])
        ],
        "partitions": [{"name": t["name"], "mode": "import", "source": {"type": "m", "expression": m_expression(t)}}],
    }


def relationship_tmsl(r: dict) -> dict:
    from_table, from_col = r["from"].split(".", 1)
    to_table, to_col = r["to"].split(".", 1)
    rel = {
        "name": f"{from_table}_{to_table}",
        "fromTable": from_table,
        "fromColumn": from_col,
        "toTable": to_table,
        "toColumn": to_col,
    }
    if r.get("security") == "bothDirections":
        rel["crossFilteringBehavior"] = "bothDirections"
        rel["securityFilteringBehavior"] = "bothDirections"
    return rel


def role_tmsl(role: dict) -> dict:
    return {
        "name": role["name"],
        "modelPermission": "read",
        "tablePermissions": [{"name": role["table"], "filterExpression": role["filter"]}],
    }


def model_bim(m: dict) -> dict:
    return {
        "compatibilityLevel": 1567,
        "model": {
            "culture": "en-US",
            "defaultPowerBIDataSourceVersion": "powerBI_V3",
            "tables": [table_tmsl(t) for t in m["tables"]],
            "relationships": [relationship_tmsl(r) for r in m.get("relationships", [])],
            "roles": [role_tmsl(r) for r in m.get("roles", [])],
        },
    }


def shape(bim: dict) -> dict:
    m = bim["model"]

    def expr(e: object) -> str | None:
        return "\n".join(e) if isinstance(e, list) else e if isinstance(e, str) else None

    return {
        "tables": sorted(
            (
                t["name"],
                tuple(
                    (c["name"], c["dataType"], expr(c.get("expression")))
                    for c in t.get("columns", [])
                    if c.get("type") != "rowNumber"
                ),
                expr(t["partitions"][0]["source"]["expression"]),
            )
            for t in m.get("tables", [])
        ),
        "relationships": sorted(
            (
                f"{r['fromTable']}.{r['fromColumn']}",
                f"{r['toTable']}.{r['toColumn']}",
                r.get("crossFilteringBehavior", "oneDirection"),
                r.get("securityFilteringBehavior", "oneDirection"),
            )
            for r in m.get("relationships", [])
        ),
        "roles": sorted(
            (r["name"], tp["name"], tp.get("filterExpression"))
            for r in m.get("roles", [])
            for tp in r.get("tablePermissions", [])
        ),
    }


def apps(spec: dict, reads: str) -> list[dict]:
    return [a for a in spec["apps"] if a.get("reads") == reads]


def unlicensed(spec: dict, sku: str) -> list[str]:
    return [p for lic in spec["licences"] if lic["sku"] == sku for p in lic.get("except", [])]


def role_members(m: dict) -> dict[str, list[str]]:
    return {
        r["name"]: list(r.get("members", {}).get("users", [])) + list(r.get("members", {}).get("groups", []))
        for r in m.get("roles", [])
    }


if __name__ == "__main__":
    spec = load()
    what = sys.argv[1]
    if what == "personas":
        print("\n".join(spec["personas"]))
    elif what == "unlicensed":
        print("\n".join(unlicensed(spec, sys.argv[2])))
    elif what == "groups":
        print(json.dumps(spec["groups"]))
    elif what == "apps":
        print(json.dumps(spec["apps"]))
    elif what == "members":
        print(json.dumps(role_members(model(spec, sys.argv[2])[1])))
    else:
        sys.exit(f"unknown: {what}")
