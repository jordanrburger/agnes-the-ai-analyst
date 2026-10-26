import base64
import json
import os
import sys
import time

import pbi

WS_NAME = os.environ.get("WS_NAME", "pbi-sales-prod")
MODEL_NAME = "pbi-sales"
MEMBERS = [
    ("pbi-viewer-acme", "Viewer"),
    ("pbi-viewer-globex", "Viewer"),
    ("pbi-viewer-initech", "Viewer"),
    ("pbi-viewer-norole", "Viewer"),
    ("pbi-contributor", "Contributor"),
]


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
            return c.get(loc + "/result")
    sys.exit("LRO timeout")


def ensure_workspace(c) -> str:
    found = c.get(f"{pbi.PBI_API}/groups", params={"$filter": f"name eq '{WS_NAME}'"}).json()["value"]
    if found:
        return found[0]["id"]
    r = c.post(f"{pbi.PBI_API}/groups", params={"workspaceV2": "True"}, json={"name": WS_NAME})
    r.raise_for_status()
    print(f"workspace {WS_NAME} created")
    return r.json()["id"]


def ensure_members(c, ws: str) -> None:
    wanted = [(f"{p}@{pbi.DOMAIN}", right) for p, right in MEMBERS]
    if os.environ.get("PBI_ADMIN_UPN"):
        wanted.append((os.environ["PBI_ADMIN_UPN"], "Admin"))
    users = f"{pbi.PBI_API}/groups/{ws}/users"
    have = {u["identifier"].lower(): u["groupUserAccessRight"] for u in c.get(users).json()["value"]}
    for upn, right in wanted:
        current = have.get(upn.lower())
        if current == right:
            continue
        body = {"emailAddress": upn, "identifier": upn, "groupUserAccessRight": right, "principalType": "User"}
        r = c.put(users, json=body) if current else c.post(users, json=body)
        if r.status_code != 200:
            sys.exit(f"{upn} {right}: HTTP {r.status_code} {r.text[:300]}")
        print(f"{upn} {right}: {'updated' if current else 'added'}")


def ensure_model(c, ws: str) -> str:
    found = [d for d in c.get(f"{pbi.PBI_API}/groups/{ws}/datasets").json()["value"] if d["name"] == MODEL_NAME]
    if found:
        return found[0]["id"]
    fc = pbi.client(pbi.user_token("pbi-owner", pbi.FABRIC))
    enc = lambda b: base64.b64encode(b).decode()
    body = {
        "displayName": MODEL_NAME,
        "definition": {
            "parts": [
                {
                    "path": "model.bim",
                    "payload": enc((pbi.HOME / "model" / "model.bim").read_bytes()),
                    "payloadType": "InlineBase64",
                },
                {
                    "path": "definition.pbism",
                    "payload": enc(json.dumps({"version": "4.0", "settings": {}}).encode()),
                    "payloadType": "InlineBase64",
                },
            ]
        },
    }
    r = wait_lro(fc, fc.post(f"{pbi.FABRIC_API}/workspaces/{ws}/semanticModels", json=body))
    r.raise_for_status()
    print(f"model {MODEL_NAME} created")
    return r.json()["id"]


def refresh(c, ws: str, ds: str) -> None:
    history = f"{pbi.PBI_API}/groups/{ws}/datasets/{ds}/refreshes"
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
    c = pbi.client(pbi.user_token("pbi-owner"))
    state["workspace_id"] = ensure_workspace(c)
    ensure_members(c, state["workspace_id"])
    state["dataset_id"] = ensure_model(c, state["workspace_id"])
    pbi.save_state(state)
    refresh(c, state["workspace_id"], state["dataset_id"])
    print(json.dumps(state))


if __name__ == "__main__":
    main()
