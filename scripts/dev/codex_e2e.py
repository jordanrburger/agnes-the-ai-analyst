#!/usr/bin/env python3
from __future__ import annotations

import http.server
import json
import os
import select
import shutil
import signal
import socketserver
import subprocess
import sys
import threading
import time
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from tests.fixtures import analyst_bootstrap as ab

if len(sys.argv) != 3:
    sys.exit(
        "usage: codex_e2e.py <codex-binary> <work-dir>\n"
        "Runs the Codex client end to end against a local seeded server, in an isolated HOME under\n"
        "<work-dir>/agnes-codex-e2e (only that subfolder is cleared between runs)."
    )

CX = sys.argv[1]
ROOT = Path(sys.argv[2]).resolve() / "agnes-codex-e2e"
HOME = ROOT / "home"
WS = ROOT / "ws"
DATA = ROOT / "server-data"
BIN = ROOT / "bin"
RESULTS: list[dict] = []


def record(name: str, ok: bool, **evidence) -> bool:
    RESULTS.append({"check": name, "status": "PASS" if ok else "FAIL", "evidence": evidence})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}")
    for key, value in evidence.items():
        text = value if isinstance(value, str) else json.dumps(value, default=str)
        print(f"         {key} = {text[:400]}")
    sys.stdout.flush()
    return ok


def env() -> dict:
    extra = [str(BIN), str(Path(CX).parent)]
    for tool in ("node", "git"):
        found = shutil.which(tool)
        if found:
            extra.append(str(Path(found).parent))
    return {
        "HOME": str(HOME),
        "CODEX_HOME": str(HOME / ".codex"),
        "AGNES_CONFIG_DIR": str(HOME / ".config" / "agnes"),
        "PATH": os.pathsep.join(dict.fromkeys([*extra, "/usr/bin", "/bin"])),
        "TERM": "dumb",
        "LANG": "en_US.UTF-8",
    }


def run(argv: list[str], cwd: Path | None = None, timeout: int = 300) -> subprocess.CompletedProcess:
    proc = subprocess.Popen(
        argv,
        cwd=str(cwd or ROOT),
        env=env(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        out, err = proc.communicate()
        err += "\n[e2e] TIMEOUT"
    return subprocess.CompletedProcess(argv, proc.returncode, out, err)


def agnes(*args: str, cwd: Path | None = None, timeout: int = 300) -> subprocess.CompletedProcess:
    return run([str(BIN / "agnes"), *args], cwd=cwd, timeout=timeout)


def codex(*args: str, cwd: Path | None = None, timeout: int = 120) -> subprocess.CompletedProcess:
    return run([CX, *args], cwd=cwd, timeout=timeout)


def codex_config() -> dict:
    path = HOME / ".codex" / "config.toml"
    return tomllib.loads(path.read_text()) if path.exists() else {}


class FakeModel:
    def __init__(self, logdir: Path, calls: list[dict]):
        self.logdir = logdir
        logdir.mkdir(parents=True, exist_ok=True)
        self.count = 0
        self.calls = calls
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_GET(self):
                body = json.dumps({"data": [], "models": []}).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("content-length") or 0))
                outer.count += 1
                (outer.logdir / f"req{outer.count}.json").write_bytes(raw)
                try:
                    request = json.loads(raw)
                except ValueError:
                    request = {}
                outputs = [
                    item
                    for item in request.get("input", [])
                    if isinstance(item, dict) and str(item.get("type", "")).endswith("_output")
                ]
                index = len(outputs)
                if index < len(outer.calls):
                    item = dict(outer.calls[index])
                    item.setdefault("id", f"fc_{index}")
                    item.setdefault("call_id", f"call_{index}")
                else:
                    item = {
                        "type": "message",
                        "role": "assistant",
                        "id": "msg_done",
                        "content": [{"type": "output_text", "text": "E2E-DONE"}],
                    }
                usage = {
                    "input_tokens": 100,
                    "input_tokens_details": {"cached_tokens": 20},
                    "output_tokens": 7,
                    "output_tokens_details": {"reasoning_tokens": 0},
                    "total_tokens": 107,
                }
                events = [
                    ("response.created", {"type": "response.created", "response": {"id": f"resp_{outer.count}"}}),
                    ("response.output_item.done", {"type": "response.output_item.done", "item": item}),
                    (
                        "response.completed",
                        {"type": "response.completed", "response": {"id": f"resp_{outer.count}", "usage": usage}},
                    ),
                ]
                body = "".join(f"event: {name}\ndata: {json.dumps(data)}\n\n" for name, data in events).encode()
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True

        self.server = Server(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def flags(self) -> list[str]:
        provider = f'{{name="fake",base_url="http://127.0.0.1:{self.port}/v1",wire_api="responses"}}'
        return ["-c", 'model_provider="fake"', "-c", f"model_providers.fake={provider}"]

    def tool_outputs(self) -> list[str]:
        requests = sorted(self.logdir.glob("req*.json"), key=lambda p: int(p.stem[3:]))
        if not requests:
            return []
        last = json.loads(requests[-1].read_bytes())
        return [
            json.dumps(item.get("output"))
            for item in last.get("input", [])
            if isinstance(item, dict) and str(item.get("type", "")).endswith("_output")
        ]

    def stop(self) -> None:
        self.server.shutdown()


def scripted_turn(calls: list[str], cwd: Path, label: str, wait_for_servers: tuple[str, ...]) -> list[str]:
    model = FakeModel(
        ROOT / f"model-{label}", [{"type": "custom_tool_call", "name": "exec", "input": js} for js in calls]
    )
    proc = subprocess.Popen(
        [CX, "app-server", *model.flags()],
        cwd=str(cwd),
        env=env(),
        text=True,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    ready: set[str] = set()
    counter = 0

    def send(message: dict) -> None:
        proc.stdin.write(json.dumps(message) + "\n")
        proc.stdin.flush()

    def pump(done, seconds: float):
        deadline = time.time() + seconds
        while time.time() < deadline:
            readable, _, _ = select.select([proc.stdout], [], [], 0.3)
            if not readable:
                if done(None):
                    return True
                continue
            line = proc.stdout.readline()
            if not line:
                return None
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if message.get("method") == "mcpServer/startupStatus/updated":
                params = message.get("params") or {}
                if params.get("status") == "ready":
                    ready.add(params.get("name"))
            if "method" in message and "id" in message:
                method = message["method"]
                result = (
                    {"action": "accept", "content": {}} if method.startswith("mcpServer") else {"decision": "accept"}
                )
                send({"jsonrpc": "2.0", "id": message["id"], "result": result})
            if done(message):
                return message
        return None

    def call(method: str, params: dict, seconds: float = 40):
        nonlocal counter
        counter += 1
        request_id = counter
        send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        return pump(lambda m: bool(m) and m.get("id") == request_id and "method" not in m, seconds)

    try:
        call("initialize", {"clientInfo": {"name": "agnes-e2e", "version": "0"}})
        send({"jsonrpc": "2.0", "method": "initialized"})
        started = call("thread/start", {"cwd": str(cwd)})
        thread_id = ((started or {}).get("result") or {}).get("thread", {}).get("id")
        pump(lambda m: set(wait_for_servers) <= ready, 90)
        call("turn/start", {"threadId": thread_id, "input": [{"type": "text", "text": "run the checks"}]})
        pump(lambda m: bool(m) and m.get("method") in ("turn/completed", "turn/failed"), 180)
    finally:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()
        outputs = model.tool_outputs()
        model.stop()
    return outputs


def mcp_call(server: str, tool: str, arguments: dict) -> str:
    return (
        f"const r = await tools.mcp__{server}__{tool}({json.dumps(arguments)});\n"
        "text(JSON.stringify(r).slice(0, 4000));\n"
    )


def shell_call(command: str) -> str:
    return f"const r = await tools.exec_command({json.dumps({'cmd': command})});\ntext(JSON.stringify(r).slice(0, 4000));\n"


MARKETPLACE_ID = "e2e-market"
PLUGIN_NAME = "e2e-demo"


def seed_marketplace(seeded: dict) -> None:
    from datetime import datetime, timezone

    from src.db import close_system_db, get_system_db
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_curated_subscriptions import UserCuratedSubscriptionsRepository

    plugin = DATA / "marketplaces" / MARKETPLACE_ID / "plugins" / PLUGIN_NAME
    (plugin / ".claude-plugin").mkdir(parents=True)
    (plugin / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": PLUGIN_NAME, "version": "1.0.0"}))
    (plugin / "skills" / "e2e-demo-skill").mkdir(parents=True)
    (plugin / "skills" / "e2e-demo-skill" / "SKILL.md").write_text(
        "---\nname: e2e-demo-skill\ndescription: Marker skill served by the end-to-end marketplace.\n---\n\nNothing to do.\n"
    )
    now = datetime.now(timezone.utc)
    raw = {"name": PLUGIN_NAME, "version": "1.0.0", "source": f"./plugins/{PLUGIN_NAME}"}
    conn = get_system_db()
    try:
        conn.execute(
            "INSERT INTO marketplace_registry (id, name, url, registered_at) VALUES (?, ?, ?, ?)",
            [MARKETPLACE_ID, "E2E market", "https://example.test/e2e.git", now],
        )
        conn.execute(
            "INSERT INTO marketplace_plugins (marketplace_id, name, version, raw, updated_at) VALUES (?, ?, ?, ?, ?)",
            [MARKETPLACE_ID, PLUGIN_NAME, "1.0.0", json.dumps(raw), now],
        )
        ResourceGrantsRepository(conn).create(
            group_id=seeded["everyone_group_id"],
            resource_type="marketplace_plugin",
            resource_id=f"{MARKETPLACE_ID}/{PLUGIN_NAME}",
        )
        UserCuratedSubscriptionsRepository(conn).subscribe(seeded["analyst_user_id"], MARKETPLACE_ID, PLUGIN_NAME)
    finally:
        conn.close()
    close_system_db()


def start_server() -> tuple[subprocess.Popen, str, dict]:
    DATA.mkdir(parents=True)
    seeded = ab._seed_db(DATA)
    seed_marketplace(seeded)
    port = ab._find_free_port()
    url = f"http://127.0.0.1:{port}"
    server_env = os.environ.copy()
    server_env.update(
        {
            "DATA_DIR": str(DATA),
            "TESTING": "1",
            "JWT_SECRET_KEY": "e2e-secret-key-minimum-32-characters!!",
            "AGNES_MCP_INTERNAL_URL": url,
        }
    )
    server_env.pop("LOCAL_DEV_MODE", None)
    log = open(ROOT / "server.log", "w")  # noqa: SIM115
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(REPO),
        env=server_env,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    ab._wait_for_server(url)
    return proc, url, seeded


def main() -> int:
    if ROOT.exists():
        shutil.rmtree(ROOT)
    for directory in (HOME / ".codex", HOME / ".config" / "agnes", WS, BIN):
        directory.mkdir(parents=True)
    launcher = BIN / "agnes"
    launcher.write_text(f'#!/bin/sh\nPYTHONPATH={REPO} exec {sys.executable} -m cli.main "$@"\n')
    launcher.chmod(0o755)
    version = subprocess.run([CX, "--version"], capture_output=True, text=True, check=False).stdout.strip()
    print(f"codex: {version}\nroot:  {ROOT}\n")

    server, url, seeded = start_server()
    try:
        admin = ab._login_session(url, ab.ADMIN_EMAIL, ab.ADMIN_PASSWORD)
        ab._grant_table_access(admin, seeded["everyone_group_id"], ab.LOCAL_TABLE_ID)
        ab._grant_table_access(admin, seeded["everyone_group_id"], ab.MATERIALIZED_TABLE_ID)
        pat = ab._mint_pat(url, ab.ANALYST_EMAIL, ab.ANALYST_PASSWORD, name="codex-e2e")
        host = url.split("://", 1)[1]
        sessions_dir = DATA / "user_sessions" / seeded["analyst_user_id"]
        ledger_path = WS / ".claude" / "agnes-sessions-uploaded.txt"
        policy_path = WS / ".claude" / "agnes" / "content-export.json"

        def on_server_sessions() -> list[str]:
            return sorted(p.name for p in sessions_dir.glob("*")) if sessions_dir.exists() else []

        def set_export(enabled: bool) -> None:
            body = json.loads(policy_path.read_text())
            body["session_content_export"] = enabled
            policy_path.write_text(json.dumps(body, indent=2) + "\n")

        init = agnes(
            "init",
            "--server-url",
            url,
            "--token",
            pat,
            "--workspace",
            str(WS),
            "--client",
            "claude-code",
            "--client",
            "codex",
            timeout=600,
        )
        manifest = json.loads((WS / ".agnes" / "workspace.json").read_text()) if (WS / ".agnes").exists() else {}
        record(
            "workspace: init with --client codex writes AGENTS.md, the CLAUDE.md import, the manifest and skills dir",
            init.returncode == 0
            and (WS / "AGENTS.md").exists()
            and (WS / "CLAUDE.md").read_text().startswith("@AGENTS.md")
            and manifest.get("clients") == ["claude-code", "codex"],
            rc=init.returncode,
            tail=(init.stdout + init.stderr)[-300:],
            clients=manifest.get("clients"),
        )
        policy = json.loads(policy_path.read_text()) if policy_path.exists() else {}
        record(
            "export: init writes the content-export policy, on, in one place for both clients",
            policy.get("session_content_export") is True and policy.get("recorded_by") == "agnes init",
            policy=policy,
        )
        ws_cfg = tomllib.loads((WS / ".codex" / "config.toml").read_text()) if (WS / ".codex").exists() else {}
        record(
            "workspace: .codex/config.toml grants the CLI the instance host and the two Agnes dirs, nothing wider",
            ws_cfg.get("features", {}).get("network_proxy", {}).get("domains") == {host: "allow"}
            and ws_cfg.get("sandbox_workspace_write", {}).get("writable_roots") == ["~/.config/agnes", "~/.agnes"],
            config=ws_cfg,
        )
        record(
            "workspace: project_root_markers in the user config carries .agnes/workspace.json",
            ".agnes/workspace.json" in codex_config().get("project_root_markers", []),
            markers=codex_config().get("project_root_markers"),
        )

        enable = agnes("global", "enable", "--client", "codex", timeout=600)
        cfg = codex_config()
        servers = cfg.get("mcp_servers", {})
        record(
            "global: enable converges without error",
            enable.returncode == 0,
            rc=enable.returncode,
            tail=(enable.stdout + enable.stderr)[-700:],
        )
        record(
            "global: the stdio table is the local-data server (enabled_tools) with a raised startup timeout",
            servers.get("agnes", {}).get("args") == ["mcp"]
            and servers.get("agnes", {}).get("startup_timeout_sec") == 30
            and "snapshot_create" in servers.get("agnes", {}).get("enabled_tools", [])
            and "catalog" not in servers.get("agnes", {}).get("enabled_tools", []),
            table=servers.get("agnes"),
        )
        helper = servers.get("agnes_server", {}).get("http_headers_helper", "")
        record(
            "global: the hosted HTTP MCP is registered with a headers helper and no token in the config",
            servers.get("agnes_server", {}).get("url") == f"{url}/api/mcp/http"
            and helper.endswith("mcp headers")
            and pat not in (HOME / ".codex" / "config.toml").read_text(),
            table=servers.get("agnes_server"),
        )
        headers = agnes("mcp", "headers")
        record(
            "global: `agnes mcp headers` prints the bearer header for the stored token",
            headers.returncode == 0 and json.loads(headers.stdout or "{}") == {"Authorization": f"Bearer {pat}"},
            rc=headers.returncode,
        )
        plugins = json.loads(codex("plugin", "list", "--json").stdout or "{}").get("installed", [])
        plugin_ids = sorted(p["pluginId"] for p in plugins)
        record(
            "global: served plugins and the Agnes hooks plugin are installed in Codex",
            "agnes-hooks@agnes-local" in plugin_ids and f"{PLUGIN_NAME}@agnes" in plugin_ids,
            installed=plugin_ids,
        )
        status = agnes("global", "status", "--client", "codex", "--json")
        try:
            rows = json.loads(status.stdout)
        except ValueError:
            rows = []
        flat = json.dumps(rows)
        record(
            "global: status reports the hooks as awaiting review and everything else ok",
            "awaiting_review" in flat and "drifted" not in flat and '"missing"' not in flat,
            status=rows,
        )

        update = agnes("update", "--quiet", cwd=WS, timeout=600)
        record(
            "export: init, global enable and an explicit update upload no session content",
            update.returncode == 0 and on_server_sessions() == [] and not ledger_path.exists(),
            rc=update.returncode,
            on_server=on_server_sessions(),
            ledger_exists=ledger_path.exists(),
        )

        project = WS / "projects" / "demo"
        project.mkdir(parents=True)
        seen = codex("debug", "prompt-input", cwd=project).stdout
        record(
            "codex: from a nested non-git project folder it loads the rails, the workspace instructions and a plugin skill",
            "agnes:begin" in seen
            and "snapshot_create" in seen
            and "# AGENTS.md instructions" in seen
            and "e2e-demo-skill" in seen
            and str(WS) in seen,
            rails="agnes:begin" in seen,
            workspace_doc=str(WS) in seen,
            plugin_skill="e2e-demo-skill" in seen,
        )

        trust = HOME / ".codex" / "config.toml"
        trust.write_text(trust.read_text() + "\n[projects." + json.dumps(str(WS)) + ']\ntrust_level = "trusted"\n')
        outputs = scripted_turn(
            [
                mcp_call("agnes_server", "catalog", {}),
                mcp_call("agnes", "disk_info", {}),
                mcp_call("agnes", "query", {"sql": f"SELECT COUNT(*) AS n FROM {ab.LOCAL_TABLE_ID}", "scope": "auto"}),
                shell_call("agnes catalog --json"),
                shell_call("agnes mark-private"),
            ],
            WS,
            "tools",
            ("agnes", "agnes_server"),
        )
        joined = "\n".join(outputs)
        record(
            "tools: the HTTP server's `catalog` answers with the granted tables only (PAT via the headers helper, RBAC server-side)",
            len(outputs) > 0 and ab.LOCAL_TABLE_ID in outputs[0] and ab.REMOTE_TABLE_ID not in outputs[0],
            output=outputs[0] if outputs else "",
        )
        record(
            "tools: the local stdio server answers `disk_info` and `query(scope=auto)` on the pulled table",
            len(outputs) > 2 and "Script completed" in outputs[1] and "local" in outputs[2],
            disk_info=outputs[1] if len(outputs) > 1 else "",
            query=outputs[2] if len(outputs) > 2 else "",
        )
        record(
            "cli: `agnes catalog --json` run by the model's shell inside the sandbox reaches the server",
            len(outputs) > 3 and ab.LOCAL_TABLE_ID in outputs[3],
            output=outputs[3] if len(outputs) > 3 else joined[-400:],
        )

        private_list = WS / ".claude" / "agnes-sessions-private.txt"
        private_ids = private_list.read_text().split() if private_list.exists() else []
        rollout_ids = set()
        for rollout in (HOME / ".codex" / "sessions").glob("**/rollout-*.jsonl"):
            try:
                rollout_ids.add(json.loads(rollout.read_text().splitlines()[0])["payload"]["id"])
            except (ValueError, KeyError, IndexError):
                continue
        record(
            "private: `agnes mark-private` run by Codex marks the session it runs in",
            len(private_ids) == 1 and private_ids[0] in rollout_ids,
            marked=private_ids,
            rollouts=sorted(rollout_ids),
            output=outputs[4] if len(outputs) > 4 else "",
        )

        record(
            "export: the sessions Codex ran so far (SessionStart hook ran update in each) uploaded nothing",
            on_server_sessions() == [] and not ledger_path.exists(),
            on_server=on_server_sessions(),
            ledger_exists=ledger_path.exists(),
        )
        model = FakeModel(ROOT / "model-session", [])
        session = codex(
            "exec",
            "--skip-git-repo-check",
            "--dangerously-bypass-hook-trust",
            *model.flags(),
            "say hello",
            cwd=WS,
            timeout=180,
        )
        model.stop()
        uploaded: list[Path] = []
        deadline = time.time() + 90
        while time.time() < deadline and not uploaded:
            uploaded = sorted(sessions_dir.glob("codex-*.jsonl")) if sessions_dir.exists() else []
            time.sleep(2)
        record(
            "session: the SessionEnd hook uploads the rollout to the server as codex-<id>.jsonl",
            bool(uploaded),
            exec_rc=session.returncode,
            exec_tail=(session.stdout + session.stderr)[-300:],
            uploaded=[p.name for p in uploaded],
        )
        if uploaded:
            from services.session_pipeline.lib import parse_jsonl
            from services.session_processors.usage_lib import iter_turn_usage

            records = parse_jsonl(uploaded[0])
            usage = list(iter_turn_usage(records))
            record(
                "session: the server reads the rollout as Claude-shaped records with per-turn usage",
                bool(records) and all(r.get("client") == "codex" for r in records) and bool(usage),
                kinds=sorted({r.get("type") for r in records}),
                usage=usage[:2],
            )

        first_id = uploaded[0].name[len("codex-") : -len(".jsonl")] if uploaded else ""
        retract = agnes("mark-private", "--session", first_id, timeout=120) if first_id else None
        retracted_log = WS / ".claude" / "agnes-sessions-retracted.txt"
        record(
            "private: marking an already uploaded session private removes its copy from the server",
            retract is not None
            and retract.returncode == 0
            and uploaded[0].name not in on_server_sessions()
            and retracted_log.exists()
            and f"codex-{first_id}" in retracted_log.read_text(),
            session=uploaded[0].name if uploaded else "",
            on_server=on_server_sessions(),
            tail=((retract.stdout + retract.stderr)[-300:] if retract else ""),
        )
        private_ids = private_ids + ([first_id] if first_id else [])

        late = FakeModel(
            ROOT / "model-late-private",
            [
                {"type": "custom_tool_call", "name": "exec", "input": shell_call("sleep 25")},
                {"type": "custom_tool_call", "name": "exec", "input": shell_call("agnes mark-private")},
            ],
        )
        late_run = codex(
            "exec",
            "--skip-git-repo-check",
            "--dangerously-bypass-hook-trust",
            *late.flags(),
            "think about salaries, then make this private",
            cwd=WS,
            timeout=240,
        )
        late.stop()
        late_ids = [
            i for i in (WS / ".claude" / "agnes-sessions-private.txt").read_text().split() if i not in private_ids
        ]
        late_name = f"codex-{late_ids[0]}.jsonl" if late_ids else ""
        time.sleep(10)
        ledger = ledger_path.read_text() if ledger_path.exists() else ""
        record(
            "private: a session marked private mid-run is not on the server afterwards (a turn-end push may have uploaded it first, then it is removed)",
            late_run.returncode == 0
            and bool(late_name)
            and late_name not in on_server_sessions()
            and (
                late_name[: -len(".jsonl")] not in ledger
                or late_name[: -len(".jsonl")] in (retracted_log.read_text() if retracted_log.exists() else "")
            ),
            rc=late_run.returncode,
            session=late_name,
            uploaded_by_turn_end_push=late_name[: -len(".jsonl")] in ledger,
            on_server=on_server_sessions(),
            tail=(late_run.stdout + late_run.stderr)[-300:],
        )
        private_ids = private_ids + late_ids

        set_export(False)
        off_model = FakeModel(ROOT / "model-export-off", [])
        off_run = codex(
            "exec",
            "--skip-git-repo-check",
            "--dangerously-bypass-hook-trust",
            *off_model.flags(),
            "say hello while export is off",
            cwd=WS,
            timeout=180,
        )
        off_model.stop()
        time.sleep(15)
        off_push = agnes("push", "--client", "codex", "--json", timeout=120)
        try:
            off_summary = json.loads(off_push.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            off_summary = {}
        record(
            "export: with the policy off, the SessionEnd hook and a manual push upload no Codex session",
            off_run.returncode == 0
            and off_push.returncode == 0
            and off_summary.get("sessions") == 0
            and off_summary.get("content_export", {}).get("enabled") is False
            and not any(name.startswith("codex-") for name in on_server_sessions()),
            exec_rc=off_run.returncode,
            push_rc=off_push.returncode,
            summary=off_summary,
            on_server=on_server_sessions(),
        )
        set_export(True)

        pushed = agnes("push", "--quiet", "--client", "codex", timeout=120)
        on_server = [name for name in on_server_sessions() if name.startswith("codex-")]
        record(
            "private: a full push with the policy on uploads the other Codex sessions and never a private one",
            pushed.returncode == 0
            and bool(private_ids)
            and bool(on_server)
            and not any(f"codex-{pid}.jsonl" in on_server for pid in private_ids),
            rc=pushed.returncode,
            on_server=on_server,
            private=private_ids,
        )

        remove = agnes("init", "--workspace", str(WS), "--remove-client", "codex")
        for _attempt in range(24):
            disable = agnes("global", "disable", "--client", "codex", timeout=300)
            if "holds the convergence lock" not in (disable.stdout + disable.stderr):
                break
            time.sleep(5)
        after = codex_config()
        record(
            "removal: remove-client and disable leave no Agnes MCP table, plugin or workspace file behind",
            remove.returncode == 0
            and disable.returncode == 0
            and not {"agnes", "agnes_server"} & set(after.get("mcp_servers", {}))
            and not (WS / "AGENTS.md").exists()
            and not (WS / ".codex").exists()
            and not json.loads(codex("plugin", "list", "--json").stdout or "{}").get("installed"),
            mcp_servers=sorted(after.get("mcp_servers", {})),
            remove_tail=(remove.stdout + remove.stderr)[-200:],
            disable_tail=(disable.stdout + disable.stderr)[-300:],
        )
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()

    (ROOT / "results.json").write_text(json.dumps({"codex": version, "results": RESULTS}, indent=1, default=str))
    failed = [r for r in RESULTS if r["status"] == "FAIL"]
    print(f"\nsummary: {len(RESULTS) - len(failed)} passed, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
