import base64
import json
import sys

import pbi
import spec
from setup_workspace import wait_lro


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


def report_json(visuals: dict[str, list[str]]) -> dict:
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
                "visualContainers": [table_visual(i, t, c) for i, (t, c) in enumerate(visuals.items())],
            }
        ],
    }


def report_definition(model_id: str, report: dict) -> dict:
    pbir = {
        "version": "1.0",
        "datasetReference": {
            "byConnection": {
                "connectionString": None,
                "pbiServiceModelId": None,
                "pbiModelVirtualServerName": "sobe_wowvirtualserver",
                "pbiModelDatabaseName": model_id,
                "name": "EntityDataSource",
                "connectionType": "pbiServiceXmlaStyleLive",
            }
        },
    }
    return {
        "parts": [
            {"path": "definition.pbir", "payload": enc(pbir), "payloadType": "InlineBase64"},
            {"path": "report.json", "payload": enc(report_json(report["visuals"])), "payloadType": "InlineBase64"},
        ]
    }


def ensure_report(fc, ws_id: str, model_id: str, report: dict) -> str:
    reports = f"{pbi.FABRIC_API}/workspaces/{ws_id}/reports"
    existing = [r for r in fc.get(reports).json()["value"] if r["displayName"] == report["name"]]
    body = {"definition": report_definition(model_id, report)}
    if existing:
        report_id = existing[0]["id"]
        r = wait_lro(fc, fc.post(f"{reports}/{report_id}/updateDefinition", json=body))
        if r.status_code >= 300:
            sys.exit(f"update report {report['name']}: HTTP {r.status_code} {r.text[:500]}")
        print(f"report {report['name']}: definition applied from the spec")
        return report_id
    r = wait_lro(fc, fc.post(reports, json={"displayName": report["name"], **body}))
    print(f"create report {report['name']}: {r.status_code} {r.text[:500]}")
    if r.status_code >= 300:
        sys.exit(1)
    return r.json()["id"]


def export_pbix(c, ws_id: str, report_id: str, name: str) -> None:
    url = f"{pbi.PBI_API}/groups/{ws_id}/reports/{report_id}/Export"
    r = c.get(url, params={"downloadType": "IncludeModel"}, follow_redirects=True)
    r.raise_for_status()
    out = pbi.HOME / "model" / f"{name}.pbix"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(r.content)
    print(f"wrote {out} ({len(r.content)} bytes)")


def main() -> None:
    state = pbi.load_state()
    for ws in spec.workspaces(spec.load()):
        ws_state = state["workspaces"][ws["name"]]
        fc = pbi.client(pbi.user_token(ws["created_by"], pbi.FABRIC))
        c = pbi.client(pbi.user_token(ws["created_by"]))
        for report in ws.get("reports", []):
            report_id = ensure_report(fc, ws_state["id"], ws_state["models"][report["model"]], report)
            ws_state.setdefault("reports", {})[report["name"]] = report_id
            pbi.save_state(state)
            export_pbix(c, ws_state["id"], report_id, report["model"])
    print(json.dumps(state))


if __name__ == "__main__":
    main()
