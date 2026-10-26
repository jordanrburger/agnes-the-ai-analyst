import json
import time

import pbi

STATE = pbi.load_state()
WS, DS = STATE["workspace_id"], STATE["dataset_id"]
PERSONAS = [
    "pbi-viewer-acme",
    "pbi-viewer-globex",
    "pbi-viewer-initech",
    "pbi-viewer-norole",
    "pbi-contributor",
    "pbi-owner",
]
QUERIES = {
    "Sales": 'EVALUATE SUMMARIZECOLUMNS(Sales[Customer Name], "orders", COUNTROWS(Sales))',
    "OrderLines": 'EVALUATE ROW("lines", COUNTROWS(OrderLines))',
    "Products": 'EVALUATE ROW("products", COUNTROWS(Products))',
}


def dax(c, q, impersonate=None):
    body = {"queries": [{"query": q}], "serializerSettings": {"includeNulls": True}}
    if impersonate:
        body["impersonatedUserName"] = f"{impersonate}@{pbi.DOMAIN}"
    r = c.post(f"{pbi.PBI_API}/datasets/{DS}/executeQueries", json=body)
    if r.status_code != 200:
        return f"HTTP {r.status_code}: {r.text[:200]}"
    res = r.json()["results"][0]
    if "error" in res:
        return f"error: {json.dumps(res['error'])[:200]}"
    return res["tables"][0]["rows"]


def impersonated():
    print("== RLS as each persona (executeQueries by pbi-owner with impersonatedUserName) ==")
    c = pbi.client(pbi.user_token("pbi-owner"))
    for p in PERSONAS[:-1]:
        print(f"-- {p}")
        for name, q in QUERIES.items():
            print(f"   {name}: {dax(c, q, p)}")


def personas():
    print("== personas, own token (Viewers have no Build: expect HTTP 404; Contributor/Owner bypass RLS) ==")
    for p in PERSONAS:
        c = pbi.client(pbi.user_token(p))
        ws_seen = [g["name"] for g in c.get(f"{pbi.PBI_API}/groups").json().get("value", [])]
        print(f"-- {p}: workspaces={ws_seen}")
        for name, q in QUERIES.items():
            print(f"   {name}: {dax(c, q)}")


def service_principal():
    print("== service principal pbi-admin-reader ==")
    c = pbi.client(pbi.sp_token())
    r = c.get(f"{pbi.PBI_API}/admin/groups", params={"$top": 50, "$filter": f"id eq '{WS}'", "$expand": "users"})
    print(f"admin/groups: HTTP {r.status_code}")
    if r.status_code == 200:
        for g in r.json()["value"]:
            print(
                f"   {g['name']} type={g.get('type')} dedicated={g.get('isOnDedicatedCapacity')} users="
                + str(
                    [
                        (u.get("identifier"), u.get("principalType"), u.get("groupUserAccessRight"))
                        for u in g.get("users", [])
                    ]
                )
            )
    else:
        print("   " + r.text[:300])
    r = c.get(f"{pbi.PBI_API}/groups")
    print(f"non-admin GET /groups as SP: HTTP {r.status_code} {r.text[:200]}")
    r = c.post(
        f"{pbi.PBI_API}/admin/workspaces/getInfo",
        params={"datasetSchema": "true", "datasetExpressions": "true", "getArtifactUsers": "true", "lineage": "true"},
        json={"workspaces": [WS]},
    )
    print(f"scanner getInfo: HTTP {r.status_code} {r.text[:200]}")
    if r.status_code != 202:
        return
    sid = r.json()["id"]
    for _ in range(30):
        time.sleep(3)
        if c.get(f"{pbi.PBI_API}/admin/workspaces/scanStatus/{sid}").json().get("status") == "Succeeded":
            break
    res = c.get(f"{pbi.PBI_API}/admin/workspaces/scanResult/{sid}").json()
    (pbi.HOME / "scan-result.json").write_text(json.dumps(res, indent=2) + "\n")
    for ws in res.get("workspaces", []):
        for d in ws.get("datasets", []):
            print(f"   dataset {d['name']}: tables={[t['name'] for t in d.get('tables', [])]}")
            for role in d.get("roles", []):
                print(
                    f"   role {role['name']}: members={role.get('members')} filters={[(tp['name'], tp.get('filterExpression')) for tp in role.get('tablePermissions', [])]}"
                )
            print(f"   users={[(u.get('identifier'), u.get('datasetUserAccessRight')) for u in d.get('users', [])]}")
        print(
            f"   workspace users={[(u.get('identifier'), u.get('principalType'), u.get('groupUserAccessRight')) for u in ws.get('users', [])]}"
        )


if __name__ == "__main__":
    personas()
    impersonated()
    service_principal()
