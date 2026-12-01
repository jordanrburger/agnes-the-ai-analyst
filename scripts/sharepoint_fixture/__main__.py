from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, NoReturn

from scripts.sharepoint_fixture.content import FOLDERS, SHEET_KEY, write_fixture

GRAPH = "https://graph.microsoft.com/v1.0"
REPLICATION_MARKERS = ("not be found", "does not exist", "cannot be found")


def die(message: str) -> NoReturn:
    print(message, file=sys.stderr)
    raise SystemExit(2)


def load_manifest(path: Path) -> dict:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def save_manifest(path: Path, manifest: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def guard_manifest(manifest: dict, tenant: str) -> None:
    recorded = manifest.get("tenant_id")
    if recorded and recorded != tenant:
        die(f"refusing: the manifest records tenant {recorded}, --tenant is {tenant}")


def jwt_tenant(token: str) -> str:
    payload = token.split(".")[1]
    payload += "=" * (-len(payload) % 4)
    return json.loads(base64.urlsafe_b64decode(payload)).get("tid", "")


def env_value(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        die(f"environment variable {name} is not set")
    return value


class Graph:
    def __init__(self, tenant: str, client_id_env: str, client_secret_env: str):
        form = urllib.parse.urlencode(
            {
                "grant_type": "client_credentials",
                "client_id": env_value(client_id_env),
                "client_secret": env_value(client_secret_env),
                "scope": "https://graph.microsoft.com/.default",
            }
        ).encode()
        url = f"https://login.microsoftonline.com/{urllib.parse.quote(tenant, safe='')}/oauth2/v2.0/token"
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=form, method="POST"), timeout=60) as resp:
                self.token = json.loads(resp.read())["access_token"]
        except urllib.error.HTTPError as e:
            die(f"token request refused ({e.code})")
        if jwt_tenant(self.token) != tenant:
            die("refusing: the Graph token belongs to a different tenant than --tenant")

    def request(self, method: str, path: str, *, json_body: Any = None, content: bytes | None = None) -> Any:
        url = path if path.startswith("https://") else GRAPH + path
        data = json.dumps(json_body).encode() if json_body is not None else content
        for attempt in range(6):
            req = urllib.request.Request(url, data=data, method=method)
            req.add_header("Authorization", f"Bearer {self.token}")
            if json_body is not None:
                req.add_header("Content-Type", "application/json")
            try:
                with urllib.request.urlopen(req, timeout=120) as resp:
                    raw = resp.read()
                    return json.loads(raw) if raw else {}
            except urllib.error.HTTPError as e:
                if e.code in (429, 503) and attempt < 5:
                    time.sleep(int(e.headers.get("Retry-After", "5")))
                    continue
                if e.code == 404:
                    return None
                raise RuntimeError(f"{method} {path}: {e.code} {e.read().decode('utf-8', 'replace')[:300]}") from e
        raise RuntimeError(f"{method} {path}: throttled")


def m365(*args: str) -> Any:
    done = subprocess.run(["m365", *args, "--output", "json"], capture_output=True, text=True, timeout=180, check=False)
    if done.returncode != 0:
        raise RuntimeError(f"m365 {' '.join(args[:3])}: {(done.stderr or done.stdout)[:400]}")
    return json.loads(done.stdout) if done.stdout.strip() else {}


def guard_m365(tenant: str) -> None:
    done = subprocess.run(
        ["m365", "tenant", "id", "get", "--output", "text"], capture_output=True, text=True, timeout=60, check=False
    )
    if done.returncode != 0 or done.stdout.strip() != tenant:
        die("refusing: the m365 CLI is not signed in to --tenant")


def retry_replication(fn, tries: int = 20):
    for _ in range(tries):
        try:
            return fn()
        except RuntimeError as e:
            if any(marker in str(e) for marker in REPLICATION_MARKERS):
                time.sleep(30)
                continue
            raise
    raise RuntimeError("principal never replicated")


def persona_upn(persona: str, domain: str) -> str:
    return f"e2e-p-{persona}@{domain}"


def cmd_generate(args: argparse.Namespace) -> None:
    manifest_path = Path(args.manifest)
    manifest = load_manifest(manifest_path)
    guard_manifest(manifest, args.tenant)
    run_id = args.run_id or manifest.get("run_id") or uuid.uuid4().hex[:8]
    keys = write_fixture(Path(args.out), run_id)
    manifest.update({"tenant_id": args.tenant, "run_id": run_id, "files": keys, "content_dir": str(args.out)})
    save_manifest(manifest_path, manifest)
    print(f"run {run_id}: {len(keys)} files written to {args.out}")


def ensure_folder(graph: Graph, drive: str, parent_id: str, name: str) -> dict:
    existing = graph.request("GET", f"/drives/{drive}/items/{parent_id}:/{urllib.parse.quote(name)}")
    if existing:
        return existing
    return graph.request(
        "POST",
        f"/drives/{drive}/items/{parent_id}/children",
        json_body={"name": name, "folder": {}, "@microsoft.graph.conflictBehavior": "fail"},
    )


def cmd_apply(args: argparse.Namespace) -> None:
    manifest_path = Path(args.manifest)
    manifest = load_manifest(manifest_path)
    if not manifest:
        die("no manifest: run `generate` first")
    guard_manifest(manifest, args.tenant)
    content_dir = Path(manifest["content_dir"])
    web_url = f"https://{args.site_host}{args.site_path}"
    library_path = f"{args.site_path}/{args.library_path}/{args.root_name}"

    guard_m365(args.tenant)
    graph = Graph(args.tenant, args.client_id_env, args.client_secret_env)
    site = graph.request("GET", f"/sites/{args.site_host}:{args.site_path}")
    if not site:
        die("site not found")
    drives = graph.request("GET", f"/sites/{site['id']}/drives")["value"]
    drive = next((d["id"] for d in drives if d["name"] == args.library_name), None)
    if not drive:
        die(f"library {args.library_name!r} not found on the site")

    items = manifest.setdefault("items", {})
    root_id = graph.request("GET", f"/drives/{drive}/root?$select=id")["id"]
    top = ensure_folder(graph, drive, root_id, args.root_name)
    items["ROOT"] = {"id": top["id"], "path": library_path}
    for folder in FOLDERS:
        made = ensure_folder(graph, drive, top["id"], folder)
        items[folder] = {"id": made["id"], "path": f"{library_path}/{folder}"}
    for key in manifest["files"]:
        folder, name = key.split("/", 1)
        path = content_dir / key
        uploaded = graph.request(
            "PUT",
            f"/drives/{drive}/items/{items[folder]['id']}:/{urllib.parse.quote(name)}:/content",
            content=path.read_bytes(),
        )
        listed = graph.request("GET", f"/drives/{drive}/items/{uploaded['id']}?$expand=listItem($select=id)&$select=id")
        items[key] = {
            "id": uploaded["id"],
            "lid": int(listed["listItem"]["id"]),
            "path": f"{library_path}/{key}",
        }
    save_manifest(manifest_path, manifest)

    group_name = f"{args.group_prefix}G-proj"
    groups = [g for g in m365("entra", "group", "list") if g.get("displayName") == group_name]
    if groups:
        manifest["group_id"] = groups[0]["id"]
    else:
        members = ",".join(persona_upn(p, args.persona_domain) for p in ("full", "disabled"))
        created = m365(
            "entra", "group", "add", "--displayName", group_name, "--type", "security", "--memberUserNames", members
        )
        manifest["group_id"] = created["id"]
    save_manifest(manifest_path, manifest)

    retry_replication(
        lambda: m365(
            "spo",
            "folder",
            "roleinheritance",
            "break",
            "--webUrl",
            web_url,
            "--folderUrl",
            items["B"]["path"],
            "--clearExistingPermissions",
            "--force",
        )
    )
    retry_replication(
        lambda: m365(
            "spo",
            "folder",
            "roleassignment",
            "add",
            "--webUrl",
            web_url,
            "--folderUrl",
            items["B"]["path"],
            "--entraGroupId",
            manifest["group_id"],
            "--roleDefinitionName",
            "Read",
        )
    )
    direct = persona_upn("direct", args.persona_domain)
    retry_replication(lambda: m365("spo", "user", "ensure", "--webUrl", web_url, "--userName", direct))
    lid = str(items[SHEET_KEY]["lid"])
    m365(
        "spo",
        "listitem",
        "roleinheritance",
        "break",
        "--webUrl",
        web_url,
        "--listTitle",
        args.list_title,
        "--listItemId",
        lid,
        "--clearExistingPermissions",
        "--force",
    )
    retry_replication(
        lambda: m365(
            "spo",
            "listitem",
            "roleassignment",
            "add",
            "--webUrl",
            web_url,
            "--listTitle",
            args.list_title,
            "--listItemId",
            lid,
            "--upn",
            direct,
            "--roleDefinitionName",
            "Read",
        )
    )
    link = graph.request(
        "POST",
        f"/drives/{drive}/items/{items['B/linked.docx']['id']}/createLink",
        json_body={"type": "view", "scope": "organization"},
    )
    manifest["organization_link"] = (link or {}).get("link", {}).get("webUrl")
    save_manifest(manifest_path, manifest)
    print(f"fixture applied under {library_path}; manifest {manifest_path}")


def cmd_status(args: argparse.Namespace) -> None:
    manifest = load_manifest(Path(args.manifest))
    guard_manifest(manifest, args.tenant)
    print(json.dumps({k: manifest.get(k) for k in ("tenant_id", "run_id", "files", "group_id")}, indent=2))


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.sharepoint_fixture")
    parser.add_argument("--tenant", required=True, help="tenant id; must match the one recorded in the manifest")
    parser.add_argument("--manifest", required=True, help="path of the fixture manifest (written and read)")
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="write the synthetic fixture files and the manifest")
    gen.add_argument("--out", required=True)
    gen.add_argument("--run-id")
    gen.set_defaults(handler=cmd_generate)

    apply = sub.add_parser("apply", help="create folders, upload files, set permissions on the test tenant")
    apply.add_argument("--site-host", required=True)
    apply.add_argument("--site-path", required=True)
    apply.add_argument("--persona-domain", required=True)
    apply.add_argument("--library-name", default="Documents")
    apply.add_argument("--library-path", default="Shared Documents")
    apply.add_argument("--list-title", default="Documents")
    apply.add_argument("--root-name", default="zz-acl-fixture")
    apply.add_argument("--group-prefix", default="e2e-")
    apply.add_argument("--client-id-env", default="SP_FIXTURE_CLIENT_ID")
    apply.add_argument("--client-secret-env", default="SP_FIXTURE_CLIENT_SECRET")
    apply.set_defaults(handler=cmd_apply)

    status = sub.add_parser("status", help="print the manifest summary")
    status.set_defaults(handler=cmd_status)

    args = parser.parse_args()
    args.handler(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
