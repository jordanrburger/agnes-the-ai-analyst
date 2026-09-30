"""Step 6: prove both apps work and are separated.

Usage (from the Agnes repo root; its venv has msal + httpx):
  TENANT_ID=<guid> SP_HOST=<t>.sharepoint.com SP_SITE=<alias> .venv/bin/python .claude/skills/sharepoint-test-tenant/scripts/smoke.py

The 403 alone proves nothing (missing consent, propagation, wrong drive all give 403);
only a crawler 403 and a loader 201 on the SAME URL show the apps are really separated.
Never prints a token or key.
"""

import os
import sys
import time
from pathlib import Path

import httpx
import msal

TENANT = os.environ["TENANT_ID"]
SECRETS = Path(os.environ.get("SECRETS_DIR", Path.home() / ".local/share/agnes-sharepoint" / TENANT))
env = dict(l.split("=", 1) for l in (SECRETS / "apps.env").read_text().splitlines() if "=" in l)
HOST, SITE = os.environ["SP_HOST"], os.environ["SP_SITE"]
G = "https://graph.microsoft.com/v1.0"


def token(prefix: str, name: str) -> str:
    app = msal.ConfidentialClientApplication(
        env[f"{prefix}_CLIENT_ID"],
        authority=f"https://login.microsoftonline.com/{TENANT}",
        client_credential={
            "private_key": (SECRETS / f"{name}.key").read_text(),
            "thumbprint": env[f"{prefix}_THUMBPRINT"],
            "public_certificate": (SECRETS / f"{name}.crt").read_text(),
        },
    )
    r = app.acquire_token_for_client(["https://graph.microsoft.com/.default"])
    if "access_token" not in r:
        sys.exit(f"{name}: token failed: {r.get('error')} {r.get('error_description', '')[:200]}")
    return r["access_token"]


failures = 0


def check(label: str, resp: httpx.Response, expected: int) -> httpx.Response:
    global failures
    failures += resp.status_code != expected
    print(f"{'PASS' if resp.status_code == expected else 'FAIL'}  {label}: {resp.status_code} (expected {expected})")
    return resp


loader = httpx.Client(headers={"Authorization": f"Bearer {token('LOADER', 'sp-loader')}"}, timeout=30)
crawler = httpx.Client(headers={"Authorization": f"Bearer {token('CRAWLER', 'sp-crawler')}"}, timeout=30)
site = check("crawler GET site", crawler.get(f"{G}/sites/{HOST}:/sites/{SITE}"), 200).json()
drives = check("crawler GET drives", crawler.get(f"{G}/sites/{site['id']}/drives"), 200).json()["value"]
drive = drives[0]["id"]
check("crawler delta", crawler.get(f"{G}/drives/{drive}/root/delta"), 200)
url = f"{G}/drives/{drive}/root:/agnes-smoke-{int(time.time())}.txt:/content"
check("crawler write (must be refused)", crawler.put(url, content=b"smoke"), 403)
item = check("loader write, same URL", loader.put(url, content=b"smoke"), 201)
if item.status_code == 201:
    check("loader cleanup", loader.delete(f"{G}/drives/{drive}/items/{item.json()['id']}"), 204)
print(
    "ALL PASS"
    if not failures
    else f"{failures} FAILED (a fresh consent can take a few minutes to propagate; retry once)"
)
sys.exit(1 if failures else 0)
