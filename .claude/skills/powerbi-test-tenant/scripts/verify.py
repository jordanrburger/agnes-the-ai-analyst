import json
import os
import sys
import time

import pbi
import spec
from setup_workspace import directory, live_definition

FAILURES: list[str] = []


def check(name: str, got: object, want: object) -> None:
    if got == want:
        print(f"ok    {name}")
        return
    FAILURES.append(name)
    print(f"FAIL  {name}\n      got:  {got}\n      want: {want}")


def graph(url: str) -> dict:
    return pbi.graph(url)


def keys(t: dict) -> list[str]:
    if "keys_after_steps" in t:
        return sorted(str(k) for k in t["keys_after_steps"])
    cols = [c for c, _ in t["columns"]]
    key = t["key"] if isinstance(t["key"], list) else [t["key"]]
    return sorted("-".join(str(row[cols.index(k)]) for k in key) for row in t["rows"])


def key_dax(t: dict) -> str:
    key = t["key"] if isinstance(t["key"], list) else [t["key"]]
    expr = ' & "-" & '.join(f"{t['name']}[{k}]" for k in key)
    return f'EVALUATE SELECTCOLUMNS({t["name"]}, "k", {expr})'


def rows(c, ws_id: str, model_id: str, t: dict, impersonate: str | None = None) -> object:
    body: dict = {"queries": [{"query": key_dax(t)}], "serializerSettings": {"includeNulls": True}}
    if impersonate:
        body["impersonatedUserName"] = f"{impersonate}@{pbi.DOMAIN}"
    r = c.post(f"{pbi.PBI_API}/groups/{ws_id}/datasets/{model_id}/executeQueries", json=body)
    if r.status_code != 200:
        try:
            return r.json()["error"]["code"]
        except (ValueError, KeyError):
            return f"HTTP {r.status_code}"
    return sorted(str(v) for row in r.json()["results"][0]["tables"][0].get("rows", []) for v in row.values())


def licences(s: dict) -> None:
    subs = graph("https://graph.microsoft.com/v1.0/directory/subscriptions")["value"]
    for lic in s["licences"]:
        active = [x for x in subs if x["skuPartNumber"] == lic["sku"] and x["status"] == "Enabled"]
        got = [(x["isTrial"], x["totalLicenses"], x["nextLifecycleDateTime"][:10]) for x in active]
        check(f"licence {lic['sku']}", got, [(lic["kind"] == "trial", lic["quantity"], str(lic["ends"]))])
    users = directory()["users"]
    for persona in s["personas"]:
        held = graph(f"https://graph.microsoft.com/v1.0/users/{users[persona]}/licenseDetails")["value"]
        got_skus = sorted(x["skuPartNumber"] for x in held)
        want_skus = [lic["sku"] for lic in s["licences"] if persona not in spec.unlicensed(s, lic["sku"])]
        check(f"licence of {persona}", got_skus, sorted(want_skus))


def groups(s: dict) -> None:
    d = directory()
    for g in s["groups"]:
        gid = d["groups"][g["name"]]
        ids = {u: d["users"][u] for u in g["members"].get("users", [])}
        ids.update({a: d["apps"][a]["spObjectId"] for a in g["members"].get("apps", [])})
        got = {name for name, oid in ids.items() if is_member(oid, gid)}
        names = {oid: name for name, oid in ids.items()}
        url = f"https://graph.microsoft.com/v1.0/groups/{gid}/members?$select=id,displayName"
        got |= {names.get(m["id"], f"unlisted {m.get('displayName')} ({m['id']})") for m in graph(url)["value"]}
        check(f"group {g['name']} members", sorted(got), sorted(ids))


def is_member(object_id: str, group_id: str) -> bool:
    url = f"https://graph.microsoft.com/v1.0/directoryObjects/{object_id}/memberOf?$select=id"
    return any(g["id"] == group_id for g in graph(url)["value"])


def workspace_access(c, ws_id: str, ws: dict) -> None:
    d = directory()
    admin = os.environ.get("PBI_ADMIN_UPN", "").strip().lower()
    if any(e.get("global_admin") for e in ws["access"]) and not admin:
        sys.exit("PBI_ADMIN_UPN is required to verify the complete workspace access list")
    names = {v["spObjectId"]: k for k, v in d.get("apps", {}).items()}
    names.update({v: k for k, v in d.get("groups", {}).items()})
    got = []
    for u in c.get(f"{pbi.PBI_API}/groups/{ws_id}/users").json()["value"]:
        ident = u["identifier"].lower()
        if ident == admin:
            got.append(("global_admin", u["groupUserAccessRight"]))
        elif u["principalType"] in ("App", "Group"):
            got.append((names.get(u.get("graphId", u["identifier"]), u["identifier"]), u["groupUserAccessRight"]))
        else:
            got.append((ident.split("@")[0], u["groupUserAccessRight"]))
    want = [(e.get("user") or e.get("app") or e.get("group") or "global_admin", e["role"]) for e in ws["access"]]
    check(f"workspace {ws['name']} access", sorted(got), sorted(want))


def models(s: dict, ws_id: str, ws: dict, ids: dict) -> None:
    members = {e["app"] for e in ws["access"] if "app" in e}
    for app in spec.apps(s, "definitions"):
        fc = pbi.client(pbi.sp_token(pbi.FABRIC, app["name"]))
        for m in ws.get("models", []):
            if app["name"] not in members:
                url = f"{pbi.FABRIC_API}/workspaces/{ws_id}/semanticModels/{ids[m['name']]}/getDefinition"
                status = fc.post(url, params={"format": "TMSL"}).status_code
                check(f"model {m['name']} getDefinition as {app['name']} refused", status in (401, 403, 404), True)
                continue
            live = spec.shape(live_definition(fc, ws_id, ids[m["name"]]))
            want = spec.shape(spec.model_bim(m))
            for part in want:
                check(f"model {m['name']} {part} (getDefinition as {app['name']})", live[part], want[part])


def scanner(s: dict, ws_id: str, ws: dict) -> None:
    c = pbi.client(pbi.sp_token(pbi.PBI, spec.apps(s, "scanner")[0]["name"]))
    r = c.post(
        f"{pbi.PBI_API}/admin/workspaces/getInfo",
        params={"datasetSchema": "true", "datasetExpressions": "true", "getArtifactUsers": "true"},
        json={"workspaces": [ws_id]},
    )
    check("scanner getInfo accepted", r.status_code, 202)
    if r.status_code != 202:
        return
    scan = r.json()["id"]
    for _ in range(40):
        time.sleep(3)
        if c.get(f"{pbi.PBI_API}/admin/workspaces/scanStatus/{scan}").json().get("status") == "Succeeded":
            break
    result = c.get(f"{pbi.PBI_API}/admin/workspaces/scanResult/{scan}").json()
    (pbi.HOME / "scan-result.json").write_text(json.dumps(result, indent=2) + "\n")
    group_names = {v: k for k, v in directory().get("groups", {}).items()}
    datasets = {d["name"]: d for d in result["workspaces"][0].get("datasets", [])}
    for m in ws.get("models", []):
        got = {}
        for role in datasets.get(m["name"], {}).get("roles", []):
            names = []
            for mem in role.get("members", []):
                if mem.get("memberType") == "Group":
                    gid = mem["memberName"].removeprefix("obj:").split("@")[0]
                    names.append(group_names.get(gid, mem["memberName"]))
                else:
                    names.append(mem["memberName"].split("@")[0])
            got[role["name"]] = sorted(names)
        want = {k: sorted(v) for k, v in spec.role_members(m).items()}
        check(f"model {m['name']} role members (scanner as the service principal)", got, want)


def apps(s: dict) -> None:
    d = directory()
    for a in s["apps"]:
        sp = graph(f"https://graph.microsoft.com/v1.0/servicePrincipals/{d['apps'][a['name']]['spObjectId']}")
        app = graph(f"https://graph.microsoft.com/v1.0/applications(appId='{sp['appId']}')")
        got = {
            "credential": "certificate" if app["keyCredentials"] else "secret" if app["passwordCredentials"] else None,
            "redirect_uris": sorted(app["web"]["redirectUris"]),
            "assignment_required": sp["appRoleAssignmentRequired"],
        }
        want = {
            "credential": a["credential"],
            "redirect_uris": sorted(a.get("redirect_uris", [])),
            "assignment_required": a.get("assignment_required", False),
        }
        grants = graph(f"https://graph.microsoft.com/v1.0/servicePrincipals/{sp['id']}/oauth2PermissionGrants")["value"]
        got["admin_consent"] = sorted(
            x for g in grants if g["consentType"] == "AllPrincipals" for x in g["scope"].split()
        )
        want["admin_consent"] = sorted(a.get("delegated", [])) if a.get("admin_consent") else []
        users = {v: k for k, v in d["users"].items()}
        assigned = graph(f"https://graph.microsoft.com/v1.0/servicePrincipals/{sp['id']}/appRoleAssignedTo")["value"]
        got["assigned_to"] = sorted(users.get(x["principalId"], x["principalId"]) for x in assigned)
        want["assigned_to"] = sorted(s["personas"]) if a.get("assigned_to") == "personas" else []
        check(f"app {a['name']}", got, want)


def tenant_settings(s: dict) -> None:
    c = pbi.client(pbi.sp_token(pbi.FABRIC, spec.apps(s, "scanner")[0]["name"]))
    r = c.get("https://api.fabric.microsoft.com/v1/admin/tenantsettings")
    if r.status_code != 200:
        check("tenant settings readable by the service principal", r.status_code, 200)
        return
    live = {x["title"]: x for x in r.json()["tenantSettings"]}
    for t in s["tenant_settings"]:
        x = live.get(t["name"], {})
        got = (x.get("enabled"), sorted(g["name"] for g in x.get("enabledSecurityGroups", [])))
        check(f"tenant setting {t['name']}", got, (True, sorted(t["enabled_for"])))


def personas(s: dict, ws: dict, ws_id: str, ids: dict) -> None:
    tables = {m["name"]: {t["name"]: t for t in m["tables"]} for m in ws.get("models", [])}
    roles = {e.get("user"): e["role"] for e in ws["access"]}
    owner = pbi.client(pbi.user_token(ws["created_by"]))
    for exp in s["expected"]:
        persona = exp["persona"]
        own = pbi.client(pbi.user_token(persona)) if exp["via"] == "own" or roles.get(persona) == "Viewer" else None
        c, impersonate = (owner, persona) if exp["via"] == "impersonate" else (own, None)
        for model_name, by_table in tables.items():
            want_model = exp.get(model_name)
            if want_model is None:
                continue
            for t in by_table.values():
                if isinstance(want_model, str) and want_model != "all":
                    want: object = want_model
                else:
                    w = "all" if want_model == "all" else want_model.get(t["name"], "all")
                    want = keys(t) if w == "all" else sorted(str(v) for v in w)
                check(f"{persona} {model_name}.{t['name']}", rows(c, ws_id, ids[model_name], t, impersonate), want)
            if roles.get(persona) == "Viewer":
                t = next(iter(by_table.values()))
                check(
                    f"{persona} own token on {model_name} (Viewer, no Build)",
                    rows(own, ws_id, ids[model_name], t),
                    "PowerBIEntityNotFound",
                )


def main() -> None:
    pbi.require_tenant()
    s = spec.load()
    state = pbi.load_state()
    licences(s)
    groups(s)
    apps(s)
    tenant_settings(s)
    for ws in spec.workspaces(s):
        ws_state = state["workspaces"][ws["name"]]
        c = pbi.client(pbi.user_token(ws["created_by"]))
        workspace_access(c, ws_state["id"], ws)
        models(s, ws_state["id"], ws, ws_state["models"])
        scanner(s, ws_state["id"], ws)
        personas(s, ws, ws_state["id"], ws_state["models"])
    print(f"\n{'PASS' if not FAILURES else 'FAIL'}: {len(FAILURES)} difference(s) from the spec")
    sys.exit(1 if FAILURES else 0)


if __name__ == "__main__":
    main()
