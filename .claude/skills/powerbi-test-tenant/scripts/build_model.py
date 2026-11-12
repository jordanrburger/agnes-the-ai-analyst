import json
import os
import sys
from pathlib import Path

DOMAIN = os.environ["DOMAIN"]

SALES = [
    (1001, "Acme Corp", "2026-01-15", 1200.0, "EU"),
    (1002, "Acme Corp", "2026-02-03", 450.0, "EU"),
    (1003, "Acme Corp", "2026-03-21", 980.0, "US"),
    (1004, "Globex", "2026-01-09", 2300.0, "US"),
    (1005, "Globex", "2026-02-27", 150.0, "US"),
    (1006, "Globex", "2026-04-11", 760.0, "EU"),
    (1007, "Initech", "2026-01-30", 640.0, "US"),
    (1008, "Initech", "2026-03-05", 1890.0, "APAC"),
    (1009, "Umbrella", "2026-02-14", 3100.0, "EU"),
    (1010, "Umbrella", "2026-04-02", 220.0, "APAC"),
]
LINES = [
    (1, 1001, "P1", 2),
    (2, 1001, "P2", 1),
    (3, 1002, "P3", 5),
    (4, 1003, "P1", 1),
    (5, 1004, "P2", 4),
    (6, 1004, "P3", 2),
    (7, 1005, "P1", 1),
    (8, 1006, "P2", 3),
    (9, 1007, "P3", 1),
    (10, 1008, "P1", 6),
    (11, 1009, "P2", 7),
    (12, 1010, "P3", 1),
]
PRODUCTS = [("P1", "Bracket", "Hardware"), ("P2", "Sensor", "Electronics"), ("P3", "Support plan", "Services")]
ROLES = {
    "Customer Acme": ("Acme Corp", "pbi-viewer-acme"),
    "Customer Globex": ("Globex", "pbi-viewer-globex"),
    "Customer Initech": ("Initech", "pbi-viewer-initech"),
}


def literal(v: object) -> str:
    if isinstance(v, str):
        return '"' + v.replace('"', '""') + '"'
    return repr(v)


def m_table(cols: list[tuple[str, str, str]], rows: list[tuple]) -> list[str]:
    typ = ", ".join("#" + literal(name) + f" = {mtype}" for name, _, mtype in cols)
    body = ", ".join("{" + ", ".join(literal(v) for v in r) + "}" for r in rows)
    lines = ["let", f"    Source = #table(type table [{typ}], {{{body}}})"]
    date_cols = [name for name, dt, _ in cols if dt == "dateTime"]
    last = "Source"
    if date_cols:
        conv = ", ".join("{" + literal(c) + ", type date}" for c in date_cols)
        lines[-1] += ","
        lines.append(f"    Typed = Table.TransformColumnTypes(Source, {{{conv}}})")
        last = "Typed"
    lines += ["in", f"    {last}"]
    return lines


def table(name: str, cols: list[tuple[str, str, str]], rows: list[tuple]) -> dict:
    return {
        "name": name,
        "columns": [{"name": c, "dataType": dt, "sourceColumn": c, "summarizeBy": "none"} for c, dt, _ in cols],
        "partitions": [{"name": name, "mode": "import", "source": {"type": "m", "expression": m_table(cols, rows)}}],
    }


def model() -> dict:
    sales_cols = [
        ("OrderID", "int64", "Int64.Type"),
        ("Customer Name", "string", "text"),
        ("OrderDate", "dateTime", "text"),
        ("Amount", "double", "number"),
        ("Region", "string", "text"),
    ]
    line_cols = [
        ("LineID", "int64", "Int64.Type"),
        ("OrderID", "int64", "Int64.Type"),
        ("ProductID", "string", "text"),
        ("Quantity", "int64", "Int64.Type"),
    ]
    prod_cols = [("ProductID", "string", "text"), ("Product Name", "string", "text"), ("Category", "string", "text")]
    roles = [
        {
            "name": role,
            "modelPermission": "read",
            "tablePermissions": [{"name": "Sales", "filterExpression": "[Customer Name] == " + literal(customer)}],
            "members": [{"memberName": f"{persona}@{DOMAIN}", "identityProvider": "AzureAD"}],
        }
        for role, (customer, persona) in ROLES.items()
    ]
    return {
        "compatibilityLevel": 1567,
        "model": {
            "culture": "en-US",
            "defaultPowerBIDataSourceVersion": "powerBI_V3",
            "tables": [
                table("Sales", sales_cols, SALES),
                table("OrderLines", line_cols, LINES),
                table("Products", prod_cols, PRODUCTS),
            ],
            "relationships": [
                {
                    "name": "OrderLines_Sales",
                    "fromTable": "OrderLines",
                    "fromColumn": "OrderID",
                    "toTable": "Sales",
                    "toColumn": "OrderID",
                },
                {
                    "name": "OrderLines_Products",
                    "fromTable": "OrderLines",
                    "fromColumn": "ProductID",
                    "toTable": "Products",
                    "toColumn": "ProductID",
                },
            ],
            "roles": roles,
        },
    }


if __name__ == "__main__":
    default = (
        Path(os.environ.get("PBI_HOME", Path.home() / ".local/share/agnes-powerbi" / os.environ["TENANT_ID"]))
        / "model"
        / "model.bim"
    )
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else default
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(model(), indent=2) + "\n")
    print(f"wrote {out}")
