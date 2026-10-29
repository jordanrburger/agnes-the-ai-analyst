import base64
import json
import sys

import pbi
from setup_workspace import wait_lro

REPORT_NAME = "pbi-sales-report"
VISUALS = {
    "Sales": ["OrderID", "Customer Name", "Amount", "Region"],
    "OrderLines": ["LineID", "OrderID", "ProductID", "Quantity"],
    "Products": ["ProductID", "Product Name", "Category"],
}


def table_visual(idx: int, table: str, cols: list[str]) -> dict:
    alias = table[0].lower()
    pos = {"x": 20 + idx * 420, "y": 20, "z": idx, "width": 400, "height": 600}
    selects = [
        {"Column": {"Expression": {"SourceRef": {"Source": alias}}, "Property": c}, "Name": f"{table}.{c}"}
        for c in cols
    ]
    cfg = {
        "name": f"visual{idx}",
        "layouts": [{"id": 0, "position": pos}],
        "singleVisual": {
            "visualType": "tableEx",
            "projections": {"Values": [{"queryRef": f"{table}.{c}"} for c in cols]},
            "prototypeQuery": {"Version": 2, "From": [{"Name": alias, "Entity": table, "Type": 0}], "Select": selects},
            "vcObjects": {
                "title": [
                    {
                        "properties": {
                            "show": {"expr": {"Literal": {"Value": "true"}}},
                            "text": {"expr": {"Literal": {"Value": f"'{table}'"}}},
                        }
                    }
                ]
            },
        },
    }
    return {**pos, "config": json.dumps(cfg), "filters": "[]"}


def enc(d: dict) -> str:
    return base64.b64encode(json.dumps(d).encode()).decode()


def report_json() -> dict:
    return {
        "config": json.dumps({"version": "5.43", "themeCollection": {}, "activeSectionIndex": 0}),
        "layoutOptimization": 0,
        "resourcePackages": [],
        "sections": [
            {
                "name": "ReportSection1",
                "displayName": "Rows",
                "displayOption": 1,
                "width": 1300,
                "height": 720,
                "filters": "[]",
                "config": "{}",
                "visualContainers": [table_visual(i, t, c) for i, (t, c) in enumerate(VISUALS.items())],
            }
        ],
    }


def main() -> None:
    state = pbi.load_state()
    ws, ds = state["workspace_id"], state["dataset_id"]
    fc = pbi.client(pbi.user_token("pbi-owner", pbi.FABRIC))
    existing = [
        r
        for r in fc.get(f"{pbi.FABRIC_API}/workspaces/{ws}/reports").json()["value"]
        if r["displayName"] == REPORT_NAME
    ]
    if existing:
        state["report_id"] = existing[0]["id"]
    else:
        pbir = {
            "version": "1.0",
            "datasetReference": {
                "byConnection": {
                    "connectionString": None,
                    "pbiServiceModelId": None,
                    "pbiModelVirtualServerName": "sobe_wowvirtualserver",
                    "pbiModelDatabaseName": ds,
                    "name": "EntityDataSource",
                    "connectionType": "pbiServiceXmlaStyleLive",
                }
            },
        }
        body = {
            "displayName": REPORT_NAME,
            "definition": {
                "parts": [
                    {"path": "definition.pbir", "payload": enc(pbir), "payloadType": "InlineBase64"},
                    {"path": "report.json", "payload": enc(report_json()), "payloadType": "InlineBase64"},
                ]
            },
        }
        r = wait_lro(fc, fc.post(f"{pbi.FABRIC_API}/workspaces/{ws}/reports", json=body))
        print(f"create report: {r.status_code} {r.text[:500]}")
        if r.status_code >= 300:
            sys.exit(1)
        state["report_id"] = r.json()["id"]
    pbi.save_state(state)
    print(json.dumps(state))


def export_pbix() -> None:
    state = pbi.load_state()
    c = pbi.client(pbi.user_token("pbi-owner"))
    url = f"{pbi.PBI_API}/groups/{state['workspace_id']}/reports/{state['report_id']}/Export"
    r = c.get(url, params={"downloadType": "IncludeModel"}, follow_redirects=True)
    r.raise_for_status()
    out = pbi.HOME / "model" / "pbi-sales.pbix"
    out.write_bytes(r.content)
    print(f"wrote {out} ({len(r.content)} bytes)")


if __name__ == "__main__":
    main()
    export_pbix()
