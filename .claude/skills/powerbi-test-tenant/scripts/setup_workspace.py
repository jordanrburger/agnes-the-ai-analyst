import base64
import json
import os
import sys
import time

import pbi
import spec


def wait_lro(c, resp):
    if resp.status_code != 202:
        return resp
    loc = resp.headers["Location"]
    for _ in range(60):
        time.sleep(int(resp.headers.get("Retry-After", 5)))
        status = c.get(loc).json().get("status")
        if status == "Failed":
            sys.exit(f"LRO failed: {c.get(loc).text[:1000]}")
        if status == "Succeeded":
            result = c.get(loc + "/result")
            return result if result.status_code == 200 else c.get(loc)
    sys.exit("LRO timeout")


def directory() -> dict:
    path = pbi.HOME / "directory.json"
    return json.loads(path.read_text()) if path.exists() else {}


def ensure_workspace(c, ws: dict) -> str:
    found = c.get(f"{pbi.PBI_API}/groups", params={"$filter": f"name eq '{ws['name']}'"}).json()["value"]
    if found:
        return found[0]["id"]
    r = c.post(f"{pbi.PBI_API}/groups", params={"workspaceV2": "True"}, json={"name": ws["name"]})
    r.raise_for_status()
    print(f"workspace {ws['name']} created")
    return r.json()["id"]


def access_body(entry: dict) -> dict:
    if "user" in entry:
        upn = f"{entry['user']}@{pbi.DOMAIN}"
        return {"emailAddress": upn, "identifier": upn, "principalType": "User"}
    if entry.get("global_admin"):
        upn = os.environ["PBI_ADMIN_UPN"]
        return {"emailAddress": upn, "identifier": upn, "principalType": "User"}
    if "group" in entry:
        return {"identifier": directory()["groups"][entry["group"]], "principalType": "Group"}
    return {"identifier": directory()["apps"][entry["app"]]["spObjectId"], "principalType": "App"}


def workspace_role_assignments(fc, ws_id: str) -> dict[str, str]:
    url = f"{pbi.FABRIC_API}/workspaces/{ws_id}/roleAssignments"
    assignments = {}
    while url:
        r = fc.get(url)
        r.raise_for_status()
        data = r.json()
        assignments.update((a["principal"]["id"].lower(), a["id"]) for a in data["value"])
        url = data.get("continuationUri")
    return assignments


def ensure_access(c, fc, ws_id: str, ws: dict, creator: str) -> None:
    users = f"{pbi.PBI_API}/groups/{ws_id}/users"
    live = c.get(users).json()["value"]
    have: dict[str, str] = {}
    for u in live:
        for key in (u["identifier"], u.get("graphId", "")):
            if key:
                have[key.lower()] = u["groupUserAccessRight"]
    wanted = {access_body(e)["identifier"].lower() for e in ws["access"]}
    wanted.add(f"{creator}@{pbi.DOMAIN}".lower())
    assignments = None
    for u in live:
        if not {u["identifier"].lower(), u.get("graphId", "").lower()} & wanted:
            if u["principalType"] == "User":
                r = c.delete(f"{users}/{u['identifier']}")
            else:
                principal = u.get("graphId") or u["identifier"]
                if assignments is None:
                    assignments = workspace_role_assignments(fc, ws_id)
                assignment = assignments.get(principal.lower())
                if not assignment:
                    sys.exit(f"No Fabric workspace role assignment found for {principal}")
                r = fc.delete(f"{pbi.FABRIC_API}/workspaces/{ws_id}/roleAssignments/{assignment}")
            if r.status_code != 200:
                sys.exit(f"remove {u['identifier']}: HTTP {r.status_code} {r.text[:300]}")
            print(f"{u['identifier']}: removed (not in the spec)")
    for entry in ws["access"]:
        if entry.get("user") == creator:
            continue
        body = {**access_body(entry), "groupUserAccessRight": entry["role"]}
        current = have.get(body["identifier"].lower())
        if current == entry["role"]:
            continue
        r = c.put(users, json=body) if current else c.post(users, json=body)
        if r.status_code != 200:
            sys.exit(f"{body['identifier']} {entry['role']}: HTTP {r.status_code} {r.text[:300]}")
        print(f"{body['identifier']} {entry['role']}: {'updated' if current else 'added'}")


def definition(m: dict) -> dict:
    enc = lambda b: base64.b64encode(b).decode()
    parts = [
        ("model.bim", json.dumps(spec.model_bim(m)).encode()),
        ("definition.pbism", json.dumps({"version": "4.0", "settings": {}}).encode()),
    ]
    return {"parts": [{"path": p, "payload": enc(b), "payloadType": "InlineBase64"} for p, b in parts]}


def live_definition(fc, ws_id: str, model_id: str) -> dict:
    url = f"{pbi.FABRIC_API}/workspaces/{ws_id}/semanticModels/{model_id}/getDefinition"
    r = wait_lro(fc, fc.post(url, params={"format": "TMSL"}))
    r.raise_for_status()
    parts = {p["path"]: p["payload"] for p in r.json()["definition"]["parts"]}
    return json.loads(base64.b64decode(parts["model.bim"]))


def ensure_model(c, fc, ws_id: str, m: dict) -> tuple[str, bool]:
    found = [d for d in c.get(f"{pbi.PBI_API}/groups/{ws_id}/datasets").json()["value"] if d["name"] == m["name"]]
    if not found:
        body = {"displayName": m["name"], "definition": definition(m)}
        r = wait_lro(fc, fc.post(f"{pbi.FABRIC_API}/workspaces/{ws_id}/semanticModels", json=body))
        r.raise_for_status()
        print(f"model {m['name']} created")
        return r.json()["id"], True
    model_id = found[0]["id"]
    if spec.shape(live_definition(fc, ws_id, model_id)) == spec.shape(spec.model_bim(m)):
        return model_id, not last_refresh_completed(c, ws_id, model_id)
    url = f"{pbi.FABRIC_API}/workspaces/{ws_id}/semanticModels/{model_id}/updateDefinition"
    r = wait_lro(fc, fc.post(url, json={"definition": definition(m)}))
    if r.status_code >= 300:
        sys.exit(f"update {m['name']}: HTTP {r.status_code} {r.text[:500]}")
    print(f"model {m['name']} updated from the spec")
    return model_id, True


def snowflake_connection(fc) -> str:
    sf = spec.sources()["snowflake"]
    found = [x for x in fc.get(f"{pbi.FABRIC_API}/connections").json()["value"] if x["displayName"] == sf["connection"]]
    path = f"{sf['host']};{sf['warehouse']}"
    if found and found[0]["connectionDetails"].get("path", "").lower() == path.lower():
        return found[0]["id"]
    if found:
        fc.delete(f"{pbi.FABRIC_API}/connections/{found[0]['id']}").raise_for_status()
        print(f"connection {sf['connection']}: {found[0]['connectionDetails'].get('path')} != {path}, recreated")
    body = {
        "connectivityType": "ShareableCloud",
        "displayName": sf["connection"],
        "connectionDetails": {
            "type": "Snowflake",
            "creationMethod": "Snowflake.Databases",
            "parameters": [
                {"dataType": "Text", "name": "server", "value": sf["host"]},
                {"dataType": "Text", "name": "warehouse", "value": sf["warehouse"]},
                {"dataType": "Text", "name": "Implementation", "value": "2.0"},
            ],
        },
        "privacyLevel": "Organizational",
        "credentialDetails": {
            "singleSignOnType": "None",
            "connectionEncryption": "NotEncrypted",
            "skipTestConnection": False,
            "credentials": {
                "credentialType": "KeyPair",
                "identifier": sf["user"],
                "privateKey": (pbi.HOME / sf["private_key"]).read_text(),
                "passphrase": (pbi.HOME / sf["passphrase"]).read_text().strip(),
            },
        },
    }
    r = fc.post(f"{pbi.FABRIC_API}/connections", json=body)
    if r.status_code >= 300:
        sys.exit(f"create connection {sf['connection']}: HTTP {r.status_code} {r.text[:500]}")
    print(f"connection {sf['connection']} created")
    return r.json()["id"]


def bind_snowflake(c, fc, ws_id: str, model_id: str) -> None:
    conn = snowflake_connection(fc)
    for ds in c.get(f"{pbi.PBI_API}/groups/{ws_id}/datasets/{model_id}/datasources").json()["value"]:
        if ds.get("datasourceType") != "Extension" and "snowflake" not in json.dumps(ds).lower():
            continue
        if ds.get("datasourceId") == conn:
            continue
        body = {
            "connectionBinding": {
                "id": conn,
                "connectivityType": "ShareableCloud",
                "connectionDetails": {"type": "Snowflake", "path": ds["connectionDetails"]["path"]},
            }
        }
        url = f"{pbi.FABRIC_API}/workspaces/{ws_id}/semanticModels/{model_id}/bindConnection"
        r = fc.post(url, json=body)
        if r.status_code >= 300:
            sys.exit(f"bind {model_id} to {conn}: HTTP {r.status_code} {r.text[:500]}")
        print(f"model {model_id}: bound to connection {conn}")


def last_refresh_completed(c, ws_id: str, ds: str) -> bool:
    h = c.get(f"{pbi.PBI_API}/groups/{ws_id}/datasets/{ds}/refreshes", params={"$top": 1}).json()["value"]
    return bool(h) and h[0]["status"] == "Completed"


def refresh(c, ws_id: str, ds: str) -> None:
    history = f"{pbi.PBI_API}/groups/{ws_id}/datasets/{ds}/refreshes"
    c.post(history, json={"notifyOption": "NoNotification"}).raise_for_status()
    for _ in range(40):
        time.sleep(6)
        h = c.get(history, params={"$top": 1}).json()["value"]
        if not h or h[0]["status"] == "Unknown":
            continue
        if h[0]["status"] != "Completed":
            sys.exit(f"refresh {h[0]['status']}: {h[0].get('serviceExceptionJson', '')}")
        print("refresh: Completed")
        return
    sys.exit("refresh did not finish in 4 minutes")


def main() -> None:
    state = pbi.load_state()
    for ws in spec.workspaces(spec.load()):
        c = pbi.client(pbi.user_token(ws["created_by"]))
        fc = pbi.client(pbi.user_token(ws["created_by"], pbi.FABRIC))
        ws_id = ensure_workspace(c, ws)
        ensure_access(c, fc, ws_id, ws, ws["created_by"])
        ws_state = state.setdefault("workspaces", {}).setdefault(ws["name"], {})
        ws_state["id"] = ws_id
        for m in ws.get("models", []):
            model_id, changed = ensure_model(c, fc, ws_id, m)
            ws_state.setdefault("models", {})[m["name"]] = model_id
            pbi.save_state(state)
            if any("snowflake" in t.get("source", {}) for t in m["tables"]):
                bind_snowflake(c, fc, ws_id, model_id)
            if changed:
                refresh(c, ws_id, model_id)
            print(f"model {m['name']}: {'applied' if changed else 'matches the spec'}")
    pbi.save_state(state)
    print(json.dumps(state))


if __name__ == "__main__":
    main()
