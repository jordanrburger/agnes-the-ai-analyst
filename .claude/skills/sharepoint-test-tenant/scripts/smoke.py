import os
import sys
import time
from pathlib import Path

import httpx
import msal

G = "https://graph.microsoft.com/v1.0"


def token(tenant: str, secrets: Path, env: dict[str, str], prefix: str, name: str) -> str:
    app = msal.ConfidentialClientApplication(
        env[f"{prefix}_CLIENT_ID"],
        authority=f"https://login.microsoftonline.com/{tenant}",
        client_credential={
            "private_key": (secrets / f"{name}.key").read_text(),
            "thumbprint": env[f"{prefix}_THUMBPRINT"],
            "public_certificate": (secrets / f"{name}.crt").read_text(),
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


def main() -> None:
    tenant = os.environ["TENANT_ID"]
    secrets = Path(os.environ.get("SECRETS_DIR", Path.home() / ".local/share/agnes-sharepoint" / tenant))
    env = dict(line.split("=", 1) for line in (secrets / "apps.env").read_text().splitlines() if "=" in line)
    host, site_name = os.environ["SP_HOST"], os.environ["SP_SITE"]
    loader = httpx.Client(
        headers={"Authorization": f"Bearer {token(tenant, secrets, env, 'LOADER', 'sp-loader')}"}, timeout=30
    )
    crawler = httpx.Client(
        headers={"Authorization": f"Bearer {token(tenant, secrets, env, 'CRAWLER', 'sp-crawler')}"}, timeout=30
    )
    site = check("crawler GET site", crawler.get(f"{G}/sites/{host}:/sites/{site_name}"), 200).json()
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


if __name__ == "__main__":
    main()
