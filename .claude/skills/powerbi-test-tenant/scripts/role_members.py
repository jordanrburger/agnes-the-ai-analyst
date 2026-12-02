import json
import sys
import time

import pbi
import spec


def main() -> None:
    model, role_name = sys.argv[1], sys.argv[2]
    state = pbi.load_state()
    ws_id = next(ws["id"] for ws in state["workspaces"].values() if model in ws.get("models", {}))
    c = pbi.client(pbi.sp_token(pbi.PBI, spec.apps(spec.load(), "scanner")[0]["name"]))
    r = c.post(
        f"{pbi.PBI_API}/admin/workspaces/getInfo",
        params={"getArtifactUsers": "true", "datasetSchema": "true", "datasetExpressions": "true"},
        json={"workspaces": [ws_id]},
    )
    r.raise_for_status()
    scan = r.json()["id"]
    for _ in range(40):
        time.sleep(3)
        if c.get(f"{pbi.PBI_API}/admin/workspaces/scanStatus/{scan}").json().get("status") == "Succeeded":
            break
    result = c.get(f"{pbi.PBI_API}/admin/workspaces/scanResult/{scan}").json()
    ds = next(d for d in result["workspaces"][0]["datasets"] if d["name"] == model)
    role = next(x for x in ds["roles"] if x["name"] == role_name)
    print(json.dumps([{"name": m["memberName"], "type": m.get("memberType")} for m in role["members"]]))


if __name__ == "__main__":
    main()
