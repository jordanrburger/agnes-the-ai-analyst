from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import hashlib
import json
import os
import re
import signal
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

SANDBOX_LABEL = "agnes.kai-sandbox"
SANDBOX_ID_LABEL = "agnes.kai-sandbox.id"
SANDBOX_SCOPE_LABEL = "agnes.kai-sandbox.scope"
SPARE_PREFIX = "agnes-kaisbx-spare-"
KAI_WORKSPACE = "/home/kai/workspace"
APP_WORK_DIR = "work"
SOURCES = "sources.json"
STATE = "state"
PLAN = "state/unavailable-sources.json"
RESULTS = "state/results.jsonl"
EMPTY = ".empty.tar"
CHAT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")


class Refused(RuntimeError):
    pass


class Unverified(Exception):
    pass


def app_root():
    return Path(__file__).resolve().parents[3]


def importer():
    return app_root() / "scripts/ops/prepare_chat_runtime.py"


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def stamp():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dt%H%M%Sz")


def run(args, *, binary=False):
    result = subprocess.run(args, check=False, capture_output=True, text=not binary)
    if result.returncode:
        raise Refused("Command failed: " + " ".join(args[:3]))
    return result.stdout


def write_json(path, value, *, owner=None, mode=0o640):
    descriptor, temporary = tempfile.mkstemp(prefix=".kai-migration-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w") as stream:
            json.dump(value, stream, indent=1, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, mode)
        if owner:
            os.chown(temporary, *owner)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def open_dir(name, dir_fd=None):
    return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)


def open_path(path):
    path = Path(path)
    if not path.is_absolute():
        raise Refused("Expected an absolute path")
    descriptor = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    for part in path.parts[1:]:
        try:
            child = open_dir(part, descriptor)
        finally:
            os.close(descriptor)
        descriptor = child
    return descriptor


def open_root_owned(name, dir_fd=None):
    descriptor = open_path(name) if dir_fd is None else open_dir(name, dir_fd)
    if os.fstat(descriptor).st_uid != 0:
        os.close(descriptor)
        raise Refused("Expected a directory owned by root: " + str(name))
    return descriptor


def ensure_dir(parent, name, mode, uid, gid):
    try:
        os.mkdir(name, 0o700, dir_fd=parent)
        created = True
    except FileExistsError:
        created = False
    descriptor = open_dir(name, parent)
    if os.fstat(descriptor).st_uid != (0 if created else uid):
        os.close(descriptor)
        raise Refused("Unexpected owner of an existing directory: " + name)
    os.fchown(descriptor, uid, gid)
    os.fchmod(descriptor, mode)
    return descriptor


def create_at(directory, name, gid, mode=0o640):
    descriptor = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode, dir_fd=directory)
    os.fchown(descriptor, 0, gid)
    os.fchmod(descriptor, mode)
    return descriptor


def write_json_at(directory, name, value, gid, mode=0o640):
    temporary = ".tmp-" + os.urandom(8).hex()
    with os.fdopen(create_at(directory, temporary, gid, mode), "w") as stream:
        json.dump(value, stream, indent=1, sort_keys=True)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)


def read_json_at(directory, name):
    with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory)) as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode) or os.fstat(stream.fileno()).st_uid != 0:
            raise Refused("Expected a regular file owned by root: " + name)
        return json.load(stream)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def kai_state():
    scopes = run(
        [
            "docker",
            "ps",
            "-a",
            "--filter",
            "label=" + SANDBOX_LABEL + "=1",
            "--format",
            '{{.Label "' + SANDBOX_SCOPE_LABEL + '"}}',
        ]
    ).splitlines()
    if any(not scope.strip() for scope in scopes):
        raise Refused("A Kai sandbox has no gateway scope label")
    if len(set(scopes)) > 1:
        raise Refused("Kai sandboxes of more than one Kai sandbox gateway share this Docker daemon")
    names = run(["docker", "ps", "-a", "--filter", "label=" + SANDBOX_LABEL + "=1", "--format", "{{.Names}}"]).split()
    names = sorted(name for name in names if not name.startswith(SPARE_PREFIX))
    if not names:
        return []
    rows = json.loads(run(["docker", "inspect", *names]))
    return [
        {
            "container": row["Name"].lstrip("/"),
            "id": row["Id"],
            "sandbox_id": (row["Config"].get("Labels") or {}).get(SANDBOX_ID_LABEL, ""),
            "status": row["State"]["Status"],
            "started_at": row["State"].get("StartedAt"),
            "finished_at": row["State"].get("FinishedAt"),
        }
        for row in sorted(rows, key=lambda row: row["Name"])
    ]


def container_env(name):
    rows = json.loads(run(["docker", "inspect", name]))
    if len(rows) != 1:
        raise Refused("Expected exactly one container named " + name)
    return dict(item.split("=", 1) for item in rows[0]["Config"].get("Env") or [] if "=" in item)


def kai_sandbox_map(container):
    env = container_env(container)
    output = run(
        [
            "docker",
            "exec",
            container,
            "psql",
            "-U",
            env["POSTGRES_USER"],
            "-d",
            env["POSTGRES_DB"],
            "-At",
            "-F",
            " ",
            "-c",
            "SELECT sandbox_id, id FROM chat WHERE sandbox_id IS NOT NULL",
        ]
    )
    result = {}
    for line in output.splitlines():
        sandbox_id, engine_chat_id = line.split(" ", 1)
        if result.get(sandbox_id, engine_chat_id) != engine_chat_id:
            raise Refused("A Kai sandbox is bound to more than one engine chat")
        result[sandbox_id] = engine_chat_id
    return result


def app_owner(container):
    return int(run(["docker", "exec", container, "id", "-u"])), int(run(["docker", "exec", container, "id", "-g"]))


def background_inventory_from(container):
    return json.loads(
        run(
            [
                "docker",
                "exec",
                container,
                "python",
                "scripts/ops/prepare_chat_runtime.py",
                "--background",
                "--inventory",
            ]
        )
    )


def rerooted(member, name):
    entry = tarfile.TarInfo(name)
    for field in ("type", "mode", "mtime", "size", "uid", "gid", "uname", "gname", "linkname"):
        setattr(entry, field, getattr(member, field))
    if member.islnk() and member.linkname.startswith("workspace/"):
        entry.linkname = member.linkname[len("workspace/") :]
    return entry


def reroot(stream, target):
    with tarfile.open(fileobj=stream, mode="r|") as source, tarfile.open(fileobj=target, mode="w") as archive:
        count = 0
        root_seen = False
        for member in source:
            name = member.name.rstrip("/")
            if name == "workspace":
                if not member.isdir() or root_seen:
                    raise Refused("The Kai workspace root is not a directory")
                root_seen = True
                continue
            if not root_seen or not name.startswith("workspace/"):
                raise Refused("Unexpected entry outside the Kai workspace")
            archive.addfile(
                rerooted(member, name[len("workspace/") :]), source.extractfile(member) if member.isreg() else None
            )
            count += 1
        if not root_seen:
            raise Refused("The Kai workspace root is missing")
    return count


def export_sandbox(container, target):
    process = subprocess.Popen(
        ["docker", "cp", container + ":" + KAI_WORKSPACE, "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    )
    try:
        count = reroot(process.stdout, target)
    except (tarfile.TarError, Refused):
        count = None
    finally:
        process.stdout.close()
        returncode = process.wait()
    if returncode or count is None:
        raise Refused("The Kai workspace could not be copied out of the sandbox")
    return count


def reverse_inventory(inventory):
    result = {}
    for row in inventory:
        if row["engine_chat_id"] in result:
            raise Refused("Two conversations share one Kai engine chat: resolve them before exporting")
        result[row["engine_chat_id"]] = row["chat_id"]
    return result


def export(args):
    if os.geteuid():
        raise Refused("Export requires root")
    uid, gid = app_owner(args.app_container)
    parent = open_path(args.root.parent)
    try:
        root = ensure_dir(parent, args.root.name, 0o750, 0, gid)
    finally:
        os.close(parent)
    raw = ensure_dir(root, "raw", 0o700, 0, 0)
    archives_root = ensure_dir(root, "archives", 0o750, 0, gid)
    os.close(ensure_dir(root, STATE, 0o750, uid, gid))
    try:
        os.replace(SOURCES, SOURCES + ".superseded-" + stamp(), src_dir_fd=root, dst_dir_fd=raw)
    except FileNotFoundError:
        pass
    capture_id = socket.gethostname().split(".")[0].lower() + "-" + stamp()
    state = kai_state()
    write_json_at(raw, "kai-state-" + capture_id + ".json", state, 0, 0o600)
    if any(row["status"] != "exited" for row in state):
        raise Refused(
            "A Kai sandbox is not Exited: stop it as docs/native-runtime-workspace-transfer.md describes, then rerun"
        )
    inventory = background_inventory_from(args.app_container)
    by_engine = reverse_inventory(inventory)
    sandboxes = kai_sandbox_map(args.kai_db_container)
    write_json_at(raw, "inventory-" + capture_id + ".json", inventory, 0, 0o600)
    os.mkdir(capture_id, 0o750, dir_fd=archives_root)
    archives = open_root_owned(capture_id, archives_root)
    os.fchown(archives, 0, gid)
    os.fchmod(archives, 0o750)
    real, blocked, unmapped, not_pending, report = {}, [], [], [], []
    for row in state:
        engine_chat_id = sandboxes.get(row["sandbox_id"])
        if not engine_chat_id:
            unmapped.append(row["container"])
            continue
        chat_id = by_engine.get(engine_chat_id)
        if not chat_id:
            not_pending.append(row["container"])
            report.append({"container": row["container"], "ok": True, "skipped": "conversation is not pending"})
            continue
        if not CHAT_ID.fullmatch(chat_id) or chat_id in real or chat_id in blocked:
            raise Refused("Unexpected or duplicate conversation identity for " + row["container"])
        name = chat_id + ".tar"
        try:
            with os.fdopen(create_at(archives, name, gid), "wb") as target:
                files = export_sandbox(row["container"], target)
                target.flush()
                os.fsync(target.fileno())
        except (Refused, OSError, tarfile.TarError) as error:
            try:
                os.unlink(name, dir_fd=archives)
            except FileNotFoundError:
                pass
            blocked.append(chat_id)
            report.append({"chat_id": chat_id, "container": row["container"], "ok": False, "error": str(error)})
            continue
        real[chat_id] = engine_chat_id
        report.append({"chat_id": chat_id, "container": row["container"], "ok": True, "entries": files})
    if kai_state() != state:
        raise Refused("A Kai sandbox changed during the export: rerun")
    if unmapped:
        raise Refused(str(len(unmapped)) + " Kai sandboxes map to no Kai engine chat: " + " ".join(unmapped))
    with os.fdopen(create_at(archives, EMPTY, gid), "wb") as target:
        with tarfile.open(fileobj=target, mode="w"):
            pass
    write_json_at(
        root,
        SOURCES,
        {"capture_id": capture_id, "complete": True, "real": real, "blocked": blocked, "not_pending": not_pending},
        gid,
    )
    for descriptor in (archives, archives_root, raw, root):
        os.close(descriptor)
    for entry in report:
        print(json.dumps(entry))
    print(
        json.dumps(
            {"capture_id": capture_id, "real": len(real), "blocked": len(blocked), "not_pending": len(not_pending)}
        )
    )


def check(args):
    if os.geteuid():
        raise Refused("Check requires root")
    root = open_root_owned(str(args.root))
    try:
        capture_id = load_sources(args.root)["capture_id"]
        raw = open_root_owned("raw", root)
        captured = read_json_at(raw, "kai-state-" + capture_id + ".json")
        os.close(raw)
    finally:
        os.close(root)
    if kai_state() != captured:
        raise Refused("Kai sandboxes changed since capture " + capture_id)
    print(json.dumps({"kai_unchanged": True, "capture_id": capture_id, "containers": len(captured)}))


def load_sources(root_path):
    try:
        root = open_root_owned(str(root_path))
    except FileNotFoundError as error:
        raise Refused("No migration root: run the export first") from error
    try:
        sources = read_json_at(root, SOURCES)
        archives = open_root_owned("archives", root)
        os.close(open_root_owned(sources["capture_id"], archives))
        os.close(archives)
    except FileNotFoundError as error:
        raise Refused("No complete capture: run the export first") from error
    finally:
        os.close(root)
    if sources.get("complete") is not True or not CHAT_ID.fullmatch(str(sources.get("capture_id", ""))):
        raise Refused("sources.json is not a complete capture: rerun the export")
    return sources


def verified_empty(path):
    observed = os.lstat(path)
    if not stat.S_ISREG(observed.st_mode) or observed.st_uid != 0:
        raise Refused("The empty workspace archive is not a root-owned regular file")
    with tarfile.open(path, mode="r") as archive:
        if archive.getmembers():
            raise Refused("The empty workspace archive is not empty")
    return path


def application():
    sys.path.insert(0, str(app_root()))
    from src.repositories import chat_session_repo, use_pg

    if not use_pg():
        raise Refused("Background migration requires Postgres persistence")
    return chat_session_repo()


def background_inventory():
    result = subprocess.run(
        [sys.executable, str(importer()), "--background", "--inventory"],
        check=False,
        capture_output=True,
        text=True,
        cwd=app_root(),
    )
    if result.returncode:
        raise Refused("Background inventory failed: " + result.stderr.strip()[-300:])
    return {row["chat_id"]: row for row in json.loads(result.stdout)}


def in_scope(repo, days, pending):
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)
    sessions = [repo.get_session(chat_id) for chat_id in pending]
    recent = [
        session
        for session in sessions
        if session is not None and session.last_message_at is not None and session.last_message_at >= cutoff
    ]
    return [session.id for session in sorted(recent, key=lambda session: session.last_message_at, reverse=True)]


def linked(path, data):
    while path != data and data in path.parents:
        if path.is_symlink():
            return True
        path = path.parent
    return False


def host_user_files(repo, chat_id):
    from app.chat.runtime_workspace import managed_roots, workspace_dir
    from app.chat.workdir import _safe_email_dir
    from app.utils import get_data_dir

    session = repo.get_session(chat_id)
    if session is None:
        raise Unverified("conversation no longer exists")

    def fail(error):
        raise Unverified("host workspace cannot be read: " + str(error))

    try:
        data = get_data_dir()
        if data.is_symlink() or not data.is_dir():
            raise Unverified("data root is a symbolic link or not a directory")
        candidates = [data / kind / chat_id for kind in ("ephemeral_sessions", "channel_sessions", "action_sessions")]
        candidates.append(data / "users" / _safe_email_dir(session.user_email) / "sessions" / chat_id)
        if any(linked(path, data) for path in candidates):
            raise Unverified("host workspace path contains a symbolic link")
        root = workspace_dir(session)
        if root.is_symlink():
            raise Unverified("host workspace is a symbolic link")
        if not root.exists():
            return 0
        if not root.is_dir():
            raise Unverified("host workspace is not a directory")
        count = 0
        for name in os.listdir(root):
            if name in managed_roots():
                continue
            path = root / name
            if path.is_symlink() or not path.is_dir():
                count += 1
                continue
            if name == APP_WORK_DIR and not os.listdir(path):
                continue
            count += 1
            for _directory, directories, files in os.walk(path, onerror=fail):
                count += len(files) + len(directories)
        return count
    except Unverified:
        raise
    except (OSError, ValueError) as error:
        raise Unverified("host workspace cannot be verified: " + str(error)) from error


def plan(args):
    sources = load_sources(args.root)
    repo = application()
    rows = background_inventory()
    pending = {chat_id for chat_id, row in rows.items() if not row.get("prepared")}
    entries, unverified = [], []
    for chat_id in in_scope(repo, args.days, pending):
        if chat_id in sources["real"] or chat_id in sources["blocked"]:
            continue
        try:
            files = host_user_files(repo, chat_id)
        except Unverified as error:
            unverified.append({"chat_id": chat_id, "reason": str(error)})
            continue
        entries.append(
            {
                "chat_id": chat_id,
                "engine_chat_id": rows[chat_id]["engine_chat_id"],
                "source_kind": "retained_local",
                "evidence": {
                    "kai_sandbox_container": "absent in the complete capture " + sources["capture_id"],
                    "kai_snapshot_store": "none (the local Kai sandbox gateway keeps no snapshots)",
                    "host_user_files": files,
                    "checked_at": now(),
                },
            }
        )
    document = {
        "reason": "source_not_found",
        "capture_id": sources["capture_id"],
        "scope_days": args.days,
        "accepted": False,
        "accepted_by": None,
        "acceptance_reference": None,
        "entries_sha256": None,
        "entries": entries,
        "unverified": unverified,
    }
    write_json(args.root / PLAN, document)
    print(
        json.dumps(
            {
                "capture_id": sources["capture_id"],
                "planned_empty": len(entries),
                "with_host_user_files": sum(1 for entry in entries if entry["evidence"]["host_user_files"]),
                "unverified": len(unverified),
            }
        )
    )


def approve(args):
    sources = load_sources(args.root)
    path = args.root / PLAN
    document = json.loads(path.read_text())
    if document.get("capture_id") != sources["capture_id"]:
        raise Refused("The plan belongs to another capture: rerun plan")
    if document.get("accepted") is True:
        raise Refused("The plan is already accepted: rerun plan to change it")
    if document["unverified"] or any(entry["evidence"]["host_user_files"] for entry in document["entries"]):
        raise Refused("Only a plan without unverified chats and without host user files can be accepted")
    repo = application()
    for entry in document["entries"]:
        try:
            if host_user_files(repo, entry["chat_id"]):
                raise Refused("A planned conversation now has host user files: rerun plan")
        except Unverified as error:
            raise Refused("A planned conversation can no longer be verified: rerun plan") from error
    if not args.accepted_by.strip() or not args.reference.strip():
        raise Refused("Acceptance requires an operator and a reference")
    document.update(
        accepted=True,
        accepted_by=args.accepted_by.strip(),
        acceptance_reference=args.reference.strip(),
        accepted_at=now(),
        entries_sha256=digest(document["entries"]),
    )
    write_json(path, document)
    print(json.dumps({"accepted": True, "capture_id": document["capture_id"], "entries": len(document["entries"])}))


def accepted_plan(root, sources):
    document = json.loads((root / PLAN).read_text())
    if (
        document.get("accepted") is not True
        or not str(document.get("accepted_by") or "").strip()
        or not str(document.get("acceptance_reference") or "").strip()
        or document.get("capture_id") != sources["capture_id"]
        or document.get("entries_sha256") != digest(document.get("entries"))
    ):
        raise Refused("The unavailable-source plan is not accepted for this capture or changed after acceptance")
    return document


def classify(repo, chat_id, sources, document, archives, empty):
    from app.chat.runtime_handoff import engine_chat_key

    real = sources["real"]
    accepted = {
        entry["chat_id"]: entry["engine_chat_id"]
        for entry in document["entries"]
        if entry["evidence"]["host_user_files"] == 0
    }
    current = engine_chat_key(chat_id)
    if chat_id in sources["blocked"]:
        return "blocked", None, "source sandbox exists but was not exported"
    if chat_id in real:
        archive = archives / (chat_id + ".tar")
        if archive.is_file() and real[chat_id] == current:
            return "real", archive, current
        return "blocked", None, "exported archive is missing or belongs to an earlier runtime period"
    if chat_id in accepted:
        if accepted[chat_id] != current:
            return "blocked", None, "the conversation changed runtime period since the exception was accepted"
        try:
            if host_user_files(repo, chat_id) == 0:
                return "empty", empty, current
            return "blocked", None, "host workspace has user files"
        except Unverified as error:
            return "blocked", None, str(error)
    return "blocked", None, "no exported archive and no accepted unavailable-source entry"


def import_one(chat_id, source, expected_engine_key):
    result = subprocess.run(
        [
            sys.executable,
            str(importer()),
            "--background",
            "--chat-id",
            chat_id,
            "--archive",
            str(source),
            "--source-quiesced",
            "--expected-engine-key",
            expected_engine_key,
        ],
        check=False,
        capture_output=True,
        text=True,
        cwd=app_root(),
        start_new_session=True,
    )
    return result.returncode == 0, result.stderr.strip()[-300:] or "importer failed without a message"


def attempt(repo, chat_id, sources, document, archives, empty):
    kind, source, detail = classify(repo, chat_id, sources, document, archives, empty)
    if kind == "blocked":
        return kind, False, detail
    try:
        ok, error = import_one(chat_id, source, detail)
    except (OSError, subprocess.SubprocessError) as failure:
        return "failed", False, type(failure).__name__ + ": " + str(failure)
    return kind, ok, None if ok else error


def migrate(args):
    sources = load_sources(args.root)
    document = accepted_plan(args.root, sources)
    repo = application()
    archives = args.root / "archives" / sources["capture_id"]
    empty = verified_empty(archives / EMPTY)
    pending = {chat_id for chat_id, row in background_inventory().items() if not row.get("prepared")}
    scope = in_scope(repo, args.days, pending)
    if args.sample:
        selected, seen = [], set()
        for chat_id in scope:
            kind = classify(repo, chat_id, sources, document, archives, empty)[0]
            if kind in ("real", "empty") and kind not in seen:
                seen.add(kind)
                selected.append(chat_id)
            if seen == {"real", "empty"}:
                break
        missing = sorted({"real", "empty"} - seen)
        if missing:
            print(json.dumps({"sample_kinds_unavailable": missing}))
    else:
        selected = scope
    run_id = now()
    summary = {
        "run_id": run_id,
        "in_scope": len(scope),
        "attempted": 0,
        "real": 0,
        "empty": 0,
        "blocked": 0,
        "refused": 0,
        "failed": 0,
    }
    report = []
    state = {"interrupted": False, "log_failure": None}

    def request_stop(_signum, _frame):
        state["interrupted"] = True

    previous_handler = signal.signal(signal.SIGINT, request_stop)
    try:
        run_imports(args, repo, sources, document, archives, empty, selected, summary, report, state)
        unrecorded = sorted(set(selected) - {row["chat_id"] for row in report})
        if state["log_failure"] is not None:
            raise Refused(
                "The result log failed; check these conversations in the background inventory: " + " ".join(unrecorded)
            ) from state["log_failure"]
        for entry in report:
            if args.sample or not entry["ok"]:
                print(json.dumps(entry))
        if state["interrupted"]:
            print(json.dumps({**summary, "interrupted": True, "not_started": len(unrecorded)}))
            raise Refused("Interrupted: started imports were recorded, queued ones were not started; rerun to continue")
        print(json.dumps(summary))
    finally:
        signal.signal(signal.SIGINT, previous_handler)


def open_results(root):
    log = (root / RESULTS).open("a+")
    try:
        fcntl.flock(log, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        log.close()
        raise Refused("Another migrate run holds the result log") from error
    log.seek(0, os.SEEK_END)
    if log.tell():
        log.seek(log.tell() - 1)
        if log.read(1) != "\n":
            log.write("\n")
            log.flush()
    return log


def run_imports(args, repo, sources, document, archives, empty, selected, summary, report, state):
    log = open_results(args.root)
    try:
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = {}
            for chat_id in selected:
                if state["interrupted"]:
                    break
                try:
                    futures[pool.submit(attempt, repo, chat_id, sources, document, archives, empty)] = chat_id
                except RuntimeError:
                    break
            pending = set(futures)
            cancelled = False
            while pending and state["log_failure"] is None:
                if state["interrupted"] and not cancelled:
                    pool.shutdown(wait=False, cancel_futures=True)
                    cancelled = True
                    pending = {future for future in pending if not future.cancelled()}
                done, pending = wait(pending, timeout=1, return_when=FIRST_COMPLETED)
                for future in done:
                    if future.cancelled():
                        continue
                    entry = result_entry(future, futures[future], sources, document, summary)
                    try:
                        log.write(json.dumps(entry) + "\n")
                        log.flush()
                        os.fsync(log.fileno())
                    except OSError as failure:
                        state["log_failure"] = failure
                        pool.shutdown(wait=False, cancel_futures=True)
                        break
                    report.append(entry)
    finally:
        try:
            log.close()
        except OSError as failure:
            state["log_failure"] = state["log_failure"] or failure


def result_entry(future, chat_id, sources, document, summary):
    try:
        kind, ok, error = future.result()
    except Exception as failure:
        kind, ok, error = "failed", False, type(failure).__name__ + ": " + str(failure)
    if kind in ("blocked", "failed"):
        summary[kind] += 1
    else:
        summary["attempted"] += 1
        summary[kind if ok else "refused"] += 1
    entry = {
        "at": now(),
        "run_id": summary["run_id"],
        "capture_id": sources["capture_id"],
        "chat_id": chat_id,
        "kind": kind,
        "ok": ok,
        "error": error,
    }
    if kind == "empty":
        entry.update(
            source_kind="retained_local",
            accepted_by=document["accepted_by"],
            acceptance_reference=document["acceptance_reference"],
        )
    return entry


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Move Kai conversations from a local Kai sandbox gateway to the native runtime in the background"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    exporter = commands.add_parser("export", help="On the host, as root: archive every stopped Kai sandbox")
    exporter.add_argument("--app-container", required=True)
    exporter.add_argument("--kai-db-container", required=True)
    commands.add_parser("check", help="On the host: refuse if any Kai sandbox changed since the export")
    planner = commands.add_parser(
        "plan", help="In the application: list in-scope chats without a sandbox, with evidence"
    )
    planner.add_argument("--days", type=int, required=True)
    approver = commands.add_parser("approve", help="In the application: accept the planned empty workspaces")
    approver.add_argument("--accepted-by", required=True)
    approver.add_argument("--reference", required=True)
    migrator = commands.add_parser("migrate", help="In the application: import in-scope chats, newest first")
    migrator.add_argument("--days", type=int, required=True)
    migrator.add_argument("--sample", action="store_true")
    migrator.add_argument("--workers", type=int, choices=range(1, 9), default=1, metavar="1-8")
    for command in commands.choices.values():
        command.add_argument("--root", type=Path, required=True)
    args = parser.parse_args(argv)
    if not args.root.is_absolute():
        parser.error("--root must be an absolute path")
    if getattr(args, "days", 1) < 1:
        parser.error("--days must be positive")
    handlers = {"export": export, "check": check, "plan": plan, "approve": approve, "migrate": migrate}
    try:
        handlers[args.command](args)
    except (Refused, OSError, ValueError, KeyError, json.JSONDecodeError) as error:
        print(json.dumps({"ok": False, "error_type": type(error).__name__, "reason": str(error)}), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
