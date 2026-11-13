import json
import subprocess
import sys
import time
from pathlib import Path

GRAPH = "https://graph.microsoft.com/v1.0"


def m365(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["m365", "request", *args], capture_output=True, text=True, check=False)


def invite(out: Path, email: str, name: str) -> None:
    if out.exists():
        print(f"guest already recorded: {json.loads(out.read_text())['id']}")
        return
    body = {
        "invitedUserEmailAddress": email,
        "invitedUserDisplayName": name,
        "inviteRedirectUrl": "https://app.powerbi.com",
        "sendInvitationMessage": False,
    }
    r = m365(
        "--method",
        "post",
        "--url",
        f"{GRAPH}/invitations",
        "--content-type",
        "application/json",
        "--body",
        json.dumps(body),
        "--output",
        "json",
    )
    if r.returncode:
        sys.exit(f"invite failed: {r.stderr[:500]}")
    gid = json.loads(r.stdout)["invitedUser"]["id"]
    out.write_text(json.dumps({"id": gid}) + "\n")
    print(f"guest invited: {gid}")


def purge(out: Path) -> None:
    if not out.exists():
        print("no guest recorded")
        return
    gid = json.loads(out.read_text())["id"]
    m365("--method", "delete", "--url", f"{GRAPH}/users/{gid}", "--output", "none")
    for _ in range(12):
        time.sleep(10)
        if (
            m365("--method", "delete", "--url", f"{GRAPH}/directory/deletedItems/{gid}", "--output", "none").returncode
            == 0
        ):
            break
    if m365("--url", f"{GRAPH}/users/{gid}", "--output", "none").returncode == 0:
        sys.exit(f"guest {gid} still exists")
    if m365("--url", f"{GRAPH}/directory/deletedItems/{gid}", "--output", "none").returncode == 0:
        sys.exit(f"guest {gid} still in the recycle bin")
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
