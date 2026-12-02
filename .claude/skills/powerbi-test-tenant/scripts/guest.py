import json
import subprocess
import sys
import time
from pathlib import Path

GRAPH = "https://graph.microsoft.com/v1.0"


def m365(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["m365", "request", *args], capture_output=True, text=True, check=False)


def exists(url: str) -> bool:
    r = m365("--url", url, "--output", "json")
    if r.returncode == 0:
        return True
    if "Request_ResourceNotFound" in r.stderr or "404" in r.stderr:
        return False
    sys.exit(f"cannot check {url}: {r.stderr[:500]}")


def invite(out: Path, email: str, name: str) -> None:
    if out.exists():
        rec = json.loads(out.read_text())
        if rec.get("email") != email:
            sys.exit(f"{out} records a guest for another address; run remove first")
        print(f"guest already recorded: {rec['id']}")
        return
    body = {
        "invitedUserEmailAddress": email,
        "invitedUserDisplayName": name,
        "inviteRedirectUrl": "https://app.powerbi.com",
        "sendInvitationMessage": False,
    }
    r = m365(
        "--method", "post", "--url", f"{GRAPH}/invitations", "--content-type", "application/json",
        "--body", json.dumps(body), "--output", "json",
    )
    if r.returncode:
        sys.exit(f"invite failed: {r.stderr[:500]}")
    gid = json.loads(r.stdout)["invitedUser"]["id"]
    out.write_text(json.dumps({"id": gid, "email": email}) + "\n")
    print(f"guest invited: {gid}")


def purge(out: Path) -> None:
    if not out.exists():
        print("no guest recorded")
        return
    gid = json.loads(out.read_text())["id"]
    user, deleted = f"{GRAPH}/users/{gid}", f"{GRAPH}/directory/deletedItems/{gid}"
    if exists(user):
        r = m365("--method", "delete", "--url", user, "--output", "none")
        if r.returncode:
            sys.exit(f"delete {gid} failed, record kept: {r.stderr[:500]}")
        for _ in range(30):
            if exists(deleted):
                break
            time.sleep(10)
        else:
            sys.exit(f"guest {gid} did not reach the recycle bin in 5 minutes, record kept; run remove again")
    if exists(deleted):
        r = m365("--method", "delete", "--url", deleted, "--output", "none")
        if r.returncode:
            sys.exit(f"purge {gid} failed, record kept: {r.stderr[:500]}")
        for _ in range(30):
            if not exists(deleted):
                break
            time.sleep(10)
    if exists(user) or exists(deleted):
        sys.exit(f"guest {gid} still in the tenant or the recycle bin, record kept")
    out.unlink()
    print(f"guest deleted and purged: {gid}")


if __name__ == "__main__":
    action, record = sys.argv[1], Path(sys.argv[2])
    if action == "invite":
        invite(record, sys.argv[3], sys.argv[4])
    elif action == "purge":
        purge(record)
    else:
        sys.exit("usage: guest.py invite <record.json> <email> <display name> | purge <record.json>")
