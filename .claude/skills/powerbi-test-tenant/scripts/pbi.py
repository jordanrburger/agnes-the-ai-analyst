import json
import os
import subprocess
import sys
from pathlib import Path

import httpx
import msal

TENANT_ID = os.environ["TENANT_ID"]
DOMAIN = os.environ["DOMAIN"]
HOME = Path(os.environ.get("PBI_HOME", Path.home() / ".local/share/agnes-powerbi" / TENANT_ID))
SECRETS = HOME / "secrets"
STATE = HOME / "state.json"
AZ_CLI_CLIENT = "04b07795-8ddb-461a-bbee-02f9e1bf7b46"
PBI = "https://analysis.windows.net/powerbi/api/.default"
FABRIC = "https://api.fabric.microsoft.com/.default"
PBI_API = "https://api.powerbi.com/v1.0/myorg"
FABRIC_API = "https://api.fabric.microsoft.com/v1"
AUTHORITY = f"https://login.microsoftonline.com/{TENANT_ID}"


def _env(path: Path) -> dict[str, str]:
    return dict(line.split("=", 1) for line in path.read_text().splitlines() if "=" in line)


def password(persona: str) -> str:
    return _env(SECRETS / "personas.env")[persona.replace("-", "_").upper() + "_PASSWORD"]


def user_token(persona: str, scope: str = PBI) -> str:
    app = msal.PublicClientApplication(AZ_CLI_CLIENT, authority=AUTHORITY)
    r = app.acquire_token_by_username_password(f"{persona}@{DOMAIN}", password(persona), scopes=[scope])
    if "access_token" not in r:
        sys.exit(f"token for {persona} failed: {r.get('error')}: {r.get('error_description', '')[:300]}")
    return r["access_token"]


def sp_token(scope: str = PBI, app_name: str = "pbi-admin-reader") -> str:
    d = json.loads((SECRETS / f"{app_name}.json").read_text())
    if "certificate" in d:
        credential: object = {
            "private_key": (SECRETS / d["certificate"]).read_text(),
            "thumbprint": d["thumbprint"],
        }
    else:
        credential = d["secrets"][0]["value"]
    app = msal.ConfidentialClientApplication(d["appId"], authority=AUTHORITY, client_credential=credential)
    r = app.acquire_token_for_client(scopes=[scope])
    if "access_token" not in r:
        sys.exit(f"{app_name} token failed: {r.get('error')}: {r.get('error_description', '')[:300]}")
    return r["access_token"]


def require_tenant() -> None:
    out = subprocess.run(
        ["m365", "tenant", "id", "get", "--output", "text"], capture_output=True, text=True, check=False
    )
    if out.stdout.strip() != TENANT_ID:
        sys.exit(f"m365 CLI is signed into '{out.stdout.strip() or 'nothing'}', not {TENANT_ID}")


def graph(url: str, method: str = "get", body: object = None) -> dict:
    cmd = ["m365", "request", "--method", method, "--url", url, "--output", "json"]
    if body is not None:
        cmd += ["--content-type", "application/json", "--body", json.dumps(body)]
    out = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if out.returncode != 0:
        sys.exit(f"m365 request {method} {url}: {out.stderr.strip()[:300]}")
    return json.loads(out.stdout) if out.stdout.strip() else {}


def client(token: str) -> httpx.Client:
    return httpx.Client(headers={"Authorization": f"Bearer {token}"}, timeout=120)


def load_state() -> dict:
    return json.loads(STATE.read_text()) if STATE.exists() else {}


def save_state(state: dict) -> None:
    STATE.write_text(json.dumps(state, indent=2) + "\n")
