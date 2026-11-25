import base64
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import quote

import pbi
import spec

GRAPH = "https://graph.microsoft.com/v1.0"
GRAPH_APP_ID = "00000003-0000-0000-c000-000000000000"
DEFAULT_ROLE = "00000000-0000-0000-0000-000000000000"


def find(path: str, flt: str) -> dict | None:
    v = pbi.graph(f"{GRAPH}/{path}?$filter={quote(flt)}")["value"]
    return v[0] if v else None


def certificate(name: str) -> tuple[str, str, str]:
    pem = pbi.SECRETS / f"{name}.pem"
    with tempfile.TemporaryDirectory() as tmp:
        expiring = pem.exists() and (
            subprocess.run(
                ["openssl", "x509", "-checkend", str(14 * 86400)],
                input=pem.read_bytes(),
                capture_output=True,
                check=False,
            ).returncode
            != 0
        )
        if not pem.exists() or expiring:
            key, crt = f"{tmp}/key.pem", f"{tmp}/crt.pem"
            subprocess.run(
                [
                    "openssl",
                    "req",
                    "-x509",
                    "-newkey",
                    "rsa:2048",
                    "-nodes",
                    "-keyout",
                    key,
                    "-out",
                    crt,
                    "-days",
                    "90",
                    "-subj",
                    f"/CN={name}",
                ],
                check=True,
                capture_output=True,
            )
            text = Path(key).read_text() + Path(crt).read_text()
        else:
            text = pem.read_text()
        der = subprocess.run(
            ["openssl", "x509", "-outform", "der"], input=text.encode(), check=True, capture_output=True
        ).stdout
    return text, base64.b64encode(der).decode(), hashlib.sha1(der).hexdigest().upper()


def graph_scopes(names: list[str]) -> tuple[str, list[dict]]:
    sp = find("servicePrincipals", f"appId eq '{GRAPH_APP_ID}'")
    assert sp
    ids = {
        s["value"]: s["id"] for s in pbi.graph(f"{GRAPH}/servicePrincipals/{sp['id']}/oauth2PermissionScopes")["value"]
    }
    return sp["id"], [{"id": ids[n], "type": "Scope"} for n in names]


def ensure_app(a: dict, users: dict) -> dict:
    name = a["name"]
    body: dict = {"displayName": name}
    if a.get("redirect_uris"):
        body["web"] = {"redirectUris": a["redirect_uris"]}
    if a.get("delegated"):
        _, access = graph_scopes(a["delegated"])
        body["requiredResourceAccess"] = [{"resourceAppId": GRAPH_APP_ID, "resourceAccess": access}]
    app = find("applications", f"displayName eq '{name}'")
    if not app:
        app = pbi.graph(f"{GRAPH}/applications", "post", body)
        print(f"app {name}: created")
    else:
        pbi.graph(f"{GRAPH}/applications/{app['id']}", "patch", body)
    out = pbi.SECRETS / f"{name}.json"
    if a["credential"] == "certificate":
        text, key, thumb = certificate(name)
        credentials = pbi.graph(f"{GRAPH}/applications/{app['id']}?$select=keyCredentials")["keyCredentials"]
        identifier = base64.b64encode(bytes.fromhex(thumb)).decode()
        if not any(k.get("customKeyIdentifier") == identifier for k in credentials):
            if any(not k.get("key") for k in credentials):
                raise RuntimeError(f"Cannot preserve existing certificates of {name}: Graph did not return their keys")
            cred = {"type": "AsymmetricX509Cert", "usage": "Verify", "key": key, "displayName": f"CN={name}"}
            pbi.graph(f"{GRAPH}/applications/{app['id']}", "patch", {"keyCredentials": [*credentials, cred]})
            print(f"app {name}: certificate uploaded")
        (pbi.SECRETS / f"{name}.pem").write_text(text)
        out.write_text(json.dumps({"appId": app["appId"], "certificate": f"{name}.pem", "thumbprint": thumb}) + "\n")
    elif not out.exists():
        secret = pbi.graph(
            f"{GRAPH}/applications/{app['id']}/addPassword", "post", {"passwordCredential": {"displayName": name}}
        )
        out.write_text(json.dumps({"appId": app["appId"], "secrets": [{"value": secret["secretText"]}]}) + "\n")
        print(f"app {name}: secret written to {out}")
    sp = find("servicePrincipals", f"appId eq '{app['appId']}'")
    if not sp:
        sp = pbi.graph(f"{GRAPH}/servicePrincipals", "post", {"appId": app["appId"]})
        print(f"app {name}: service principal created")
    if a.get("assignment_required") and not sp.get("appRoleAssignmentRequired"):
        pbi.graph(f"{GRAPH}/servicePrincipals/{sp['id']}", "patch", {"appRoleAssignmentRequired": True})
        print(f"app {name}: assignment required")
    if a.get("admin_consent"):
        graph_sp, _ = graph_scopes([])
        scope = " ".join(a["delegated"])
        flt = quote(f"clientId eq '{sp['id']}'")
        grants = pbi.graph(f"{GRAPH}/oauth2PermissionGrants?$filter={flt}")["value"]
        grant = next((g for g in grants if g["resourceId"] == graph_sp and g["consentType"] == "AllPrincipals"), None)
        if not grant:
            pbi.graph(
                f"{GRAPH}/oauth2PermissionGrants",
                "post",
                {"clientId": sp["id"], "consentType": "AllPrincipals", "resourceId": graph_sp, "scope": scope},
            )
            print(f"app {name}: admin consent for {scope}")
        elif set(grant["scope"].split()) != set(a["delegated"]):
            pbi.graph(f"{GRAPH}/oauth2PermissionGrants/{grant['id']}", "patch", {"scope": scope})
            print(f"app {name}: admin consent changed to {scope}")
    if a.get("assigned_to") == "personas":
        have = {x["principalId"] for x in pbi.graph(f"{GRAPH}/servicePrincipals/{sp['id']}/appRoleAssignedTo")["value"]}
        for persona, uid in users.items():
            if uid not in have:
                pbi.graph(
                    f"{GRAPH}/servicePrincipals/{sp['id']}/appRoleAssignedTo",
                    "post",
                    {"principalId": uid, "resourceId": sp["id"], "appRoleId": DEFAULT_ROLE},
                )
                print(f"app {name}: assigned {persona}")
    print(f"app {name}: appId={app['appId']} sp={sp['id']} credentials={out}")
    return {"appId": app["appId"], "spObjectId": sp["id"]}


def main() -> None:
    pbi.require_tenant()
    os.umask(0o077)
    s = spec.load()
    path = pbi.HOME / "directory.json"
    d = json.loads(path.read_text())
    users = {p: d["users"][p] for p in s["personas"]}
    for a in s["apps"]:
        d.setdefault("apps", {})[a["name"]] = ensure_app(a, users)
        path.write_text(json.dumps(d, indent=2) + "\n")


if __name__ == "__main__":
    main()
