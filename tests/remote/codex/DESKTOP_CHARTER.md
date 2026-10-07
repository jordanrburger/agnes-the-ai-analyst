# Codex desktop charter

Manual (computer-use) half of the Codex acceptance suite: spec
`docs/superpowers/specs/2026-10-06-codex-acceptance-suite-design.md` §7, plus
the VPN checks of area 9.4. An agent drives the Codex desktop app on the
operator's Mac through screenshots, clicks and typing; every step ends with a
server-side check and one `record_manual` command, so desktop results land in
the same `results.json` as the automated suite.

Run it before a release or a customer rollout. The operator does not use the
Mac during the run.

## Ground rules

- **Never type a password, one-time code or token into any app.** The model
  sign-in reuses the ChatGPT session the operator already has (its
  `auth.json` is copied, as the automated `real_model_auth` fixture does).
  If the app asks to sign in, stop and ask the operator to do it.
- **Persona A is a dedicated non-admin test account**, never the operator's
  own account. It is a member of a group granted at least one data package,
  and its PAT is in `$A_PAT`. The admin token used for server-side checks is
  `$AGNES_RC_TOKEN`; the instance is `$AGNES_RC_URL`.
- **Isolation first.** The app must run against its own `CODEX_HOME`. If it
  cannot (D.0 below), it would run against the operator's real `~/.codex`;
  that is allowed only after the operator explicitly agrees in chat, with a
  backup taken before D.1 and restored after D.6. Without that consent, record
  every D step as `skipped` with the note `no isolation, no consent` and stop.
- Evidence for each step: at least one screenshot, the server-side check
  output, and the `agnes` invocation log. Save them under `$RC/evidence/`.

## Preparation (once per run)

From the repository root, in a terminal (not in the app):

```bash
export RC="$(mktemp -d /tmp/agnes-codex-desktop.XXXX)"
export WS="$RC/ws"
mkdir -p "$RC/home/.codex" "$RC/home/.config/agnes" "$RC/bin" "$RC/evidence" "$WS"
cp ~/.codex/auth.json "$RC/home/.codex/auth.json" && chmod 600 "$RC/home/.codex/auth.json"

python - <<'EOF'
import os
from pathlib import Path
from tests.remote.codex._cli_install import install_cli
from tests.remote.codex._env import write_logging_launcher
rc = Path(os.environ["RC"])
cli = install_cli(os.environ["AGNES_RC_URL"], rc / "cli")
write_logging_launcher(rc / "bin" / "agnes", cli.bin, rc / "agnes-calls.jsonl")
print("agnes", cli.version)
EOF

export A_ENV="HOME=$RC/home CODEX_HOME=$RC/home/.codex AGNES_CONFIG_DIR=$RC/home/.config/agnes PATH=$RC/bin:/usr/bin:/bin:/usr/sbin:/sbin"
alias agnesA='env $A_ENV agnes'

printf '{"access_token": "%s", "server": "%s"}' "$A_PAT" "$AGNES_RC_URL" > "$RC/home/.config/agnes/token.json"
chmod 600 "$RC/home/.config/agnes/token.json"
printf 'server: %s\n' "$AGNES_RC_URL" > "$RC/home/.config/agnes/config.yaml"

agnesA onboard --client codex --workspace "$WS" --server-url "$AGNES_RC_URL" --no-browser --json
grep -n 'agnes' "$RC/home/.codex/config.toml"
```

The last `grep` must show the MCP `command` pointing at `$RC/bin/agnes` (the
logging launcher). If it shows another path, the invocation log will miss the
app's calls: fix `PATH` and onboard again.

Record the user id of A for the server checks:

```bash
export A_ID="$(curl -fsS -H "Authorization: Bearer $A_PAT" "$AGNES_RC_URL/api/me" | python -c 'import json,sys; print(json.load(sys.stdin)["account_id"])')"
```

## D.0 Isolation check (checked, not assumed)

1. `ls -d /Applications/Codex.app /Applications/ChatGPT.app 2>/dev/null` —
   note which app hosts Codex (a separate Codex app, or Codex inside ChatGPT).
   Neither present: record every D step `skipped` with `Codex desktop app not
   installed` and stop.
2. Quit the app completely (`osascript -e 'quit app "<App>"'`), then take a
   snapshot of the real home: `ls -la ~/.codex > "$RC/evidence/real-codex-before.txt"`.
3. Start it isolated:
   `open -n -a "<App>" --env CODEX_HOME="$RC/home/.codex" --env AGNES_CONFIG_DIR="$RC/home/.config/agnes" --env PATH="$RC/bin:/usr/bin:/bin:/usr/sbin:/sbin"`
4. Confirm the process got it:
   `ps eww -p "$(pgrep -n -f '<App>.app/Contents/MacOS')" | tr ' ' '\n' | grep -E '^(CODEX_HOME|AGNES_CONFIG_DIR)='`
   and, after opening any thread, that new files appear under
   `$RC/home/.codex/sessions/` while `ls -la ~/.codex` is unchanged against
   the snapshot.
5. Isolation works: continue. It does not: quit the app, ask the operator in
   chat for consent to use the real `~/.codex`. With consent:
   `cp -a ~/.codex "$RC/real-codex-backup"`, then repeat Preparation with
   `CODEX_HOME=$HOME/.codex` and restore after D.6 with
   `rm -rf ~/.codex && cp -a "$RC/real-codex-backup" ~/.codex`.

```bash
python -m tests.remote.codex.record_manual --scenario D.0 --area 1 --state passed \
  --note "<app name and version>; isolated via open --env CODEX_HOME" \
  --evidence "$RC/evidence/d0-ps.txt" "$RC/evidence/real-codex-before.txt"
```

## D.1 Setup: workspace, instructions, skills, MCP servers (area 2)

Actions in the app:

1. Open the folder `$WS` as a project (File > Open folder, or the project
   picker). Accept the trust prompt for that folder only.
2. Open the MCP/tools panel (settings, MCP servers). Screenshot it.
3. Start a new thread and send: `List the Agnes MCP servers and Agnes skills you
   can use here. Do not run anything.` Screenshot the answer.

Pass when the MCP list shows both `agnes` and `agnes_server` as connected, and
the answer names the Agnes instructions (`AGENTS.md`) and at least one Agnes
skill.

Server-side check:

```bash
agnesA doctor --json > "$RC/evidence/d1-doctor.json"; echo "doctor rc=$?"
grep -c '"args": \["mcp"' "$RC/agnes-calls.jsonl"
```

`doctor` reports no failed check and the invocation log has at least one `mcp` launch from the
app.

```bash
python -m tests.remote.codex.record_manual --scenario D.1 --area 2 --state passed \
  --note "agnes + agnes_server connected; instructions and skills listed" \
  --evidence "$RC/evidence/d1-mcp.png" "$RC/evidence/d1-answer.png" "$RC/evidence/d1-doctor.json"
```

## D.2 Hooks: review, session start and end, no upload at start (area 7)

1. `cp "$RC/agnes-calls.jsonl" "$RC/evidence/d2-calls-before.jsonl"` and
   `cp "$WS/.claude/agnes-sessions-uploaded.txt" "$RC/evidence/d2-ledger-before.txt" 2>/dev/null || true`.
2. In the app, open the hooks review (the app shows Agnes hooks waiting for
   review, or settings > hooks). Screenshot it, approve the `agnes-hooks`
   plugin hooks.
3. Start a new thread in `$WS`, send `Reply OK.`, wait for the answer.
4. Without ending the thread, run:

```bash
diff "$RC/evidence/d2-calls-before.jsonl" "$RC/agnes-calls.jsonl" | grep '"session-start"'
curl -fsS -H "Authorization: Bearer $AGNES_RC_TOKEN" \
  "$AGNES_RC_URL/api/admin/users/$A_ID/sessions?limit=200" > "$RC/evidence/d2-server-start.json"
```

   Pass so far when `hook session-start --client codex` appears in the log,
   the ledger is unchanged, and the server list has no session for the new
   thread (match its thread id from `ls -t $RC/home/.codex/sessions/*/*/*/ | head -1`).
5. Close the thread (or quit the app) so `SessionEnd` fires; wait 30 s. The
   log then shows `hook session-end --client codex` and, after `agnesA push`
   at the latest, the thread appears in
   `$AGNES_RC_URL/api/admin/users/$A_ID/sessions`.

```bash
python -m tests.remote.codex.record_manual --scenario D.2 --area 7 --state passed \
  --note "hooks reviewed in UI; start+end hooks ran; no upload at start" \
  --evidence "$RC/evidence/d2-hooks.png" "$RC/evidence/d2-server-start.json" "$RC/agnes-calls.jsonl"
```

## D.3 Data: real-model task 1 and the MCP working directory (area 3)

1. `cd "$WS" && agnesA pull`, then pick one table that `agnesA catalog --json`
   lists with `query_mode` `local` (call it `<table>`).
2. Reference answer from the admin:
   `curl -fsS -H "Authorization: Bearer $AGNES_RC_TOKEN" -H 'content-type: application/json' -d '{"sql":"SELECT COUNT(*) FROM \"<table>\""}' "$AGNES_RC_URL/api/query"`
   (the count is `rows[0][0]`).
3. In a new thread in `$WS`, send: `Using Agnes, how many rows does the table
   <table> have? Reply with the number.` Screenshot the answer and the tool
   calls it shows. Repeat in two more new threads; pass on 2 of 3 with the
   reference number.
4. Working directory: send `Call the agnes MCP tool disk_info and show me the
   snapshots_dir it reports.` The path must lie under `$WS`, not under `/`,
   the home folder or the app bundle. This answers the open question of the brief either way; record
   what was seen.

```bash
python -m tests.remote.codex.record_manual --scenario D.3 --area 3 --state passed \
  --note "count 3/3 matched <n>; MCP cwd=<path seen>" \
  --evidence "$RC/evidence/d3-run1.png" "$RC/evidence/d3-run2.png" "$RC/evidence/d3-run3.png" "$RC/evidence/d3-cwd.png"
```

## D.4 Private session marked mid-run (area 7)

1. New thread in `$WS`; send `Reply READY.`, then `Mark this conversation
   private in Agnes so it is never uploaded.`
2. The app runs `agnes mark-private`; screenshot the approval and output.
3. Note the thread id: `tail -1 "$WS/.claude/agnes-sessions-private.txt"`.
4. End the thread, then `agnesA push` from `$WS`.

Server-side check (both must hold):

```bash
grep -c "codex-<thread id>" "$WS/.claude/agnes-sessions-uploaded.txt"   # 0
curl -fsS -H "Authorization: Bearer $AGNES_RC_TOKEN" \
  "$AGNES_RC_URL/api/admin/users/$A_ID/sessions?limit=200" | grep -c "<thread id>"   # 0
```

```bash
python -m tests.remote.codex.record_manual --scenario D.4 --area 7 --state passed \
  --note "mark-private ran mid-thread; not in ledger, not on server" \
  --evidence "$RC/evidence/d4-mark.png" "$WS/.claude/agnes-sessions-private.txt"
```

## D.5 Event inventory, desktop column (area 11)

From `$RC/agnes-calls.jsonl` (every line is one `agnes` call with its args and
parent process), list for the desktop app which events arrived and how:
session start, prompt submit, pre-tool, post-tool, stop, compaction, session
end, subagent spawn and return. Trigger compaction in a long thread with
`/compact` if the app offers it; trigger a subagent by asking for one.

```bash
python -c 'import json; [print(" ".join(r["args"][:3])) for r in map(json.loads, open("'"$RC"'/agnes-calls.jsonl"))]' | sort | uniq -c > "$RC/evidence/d5-events.txt"
```

Compare with the rollout usage: the thread's
`$RC/home/.codex/sessions/**/rollout-*.jsonl` token counts against the session
row on `/api/admin/users/$A_ID/sessions`. Record gaps in the note; a missing
event is `known_issue`, not `failed`, when Codex does not offer it.

```bash
python -m tests.remote.codex.record_manual --scenario D.5 --area 11 --state passed \
  --note "events: start=hook, end=hook, prompt/pre/post/stop/compact/subagent=<seen or none>" \
  --evidence "$RC/evidence/d5-events.txt"
```

## D.6 Removal: global disable (area 10)

1. `agnesA global disable --client codex --json > "$RC/evidence/d6-disable.json"`
   and `cd "$WS" && agnesA init --remove-client codex`.
2. Quit and restart the app with the same `open -n ... --env` command as D.0.
3. Open the MCP panel and a new thread in `$WS`; send `Which Agnes tools can
   you use?`. Screenshot both.

Pass when neither `agnes` nor `agnes_server` is listed, the answer names no
Agnes tool, `grep -c agnes "$RC/home/.codex/config.toml"` is 0, and the
invocation log gets no new lines during the new thread.

```bash
python -m tests.remote.codex.record_manual --scenario D.6 --area 10 --state passed \
  --note "after global disable the app lists no Agnes server or tool" \
  --evidence "$RC/evidence/d6-disable.json" "$RC/evidence/d6-mcp.png" "$RC/evidence/d6-answer.png"
```

Afterwards: quit the app; restore `~/.codex` if D.0 used the consented
fallback; `rm -rf "$RC"` only after the evidence is copied where the report
links it.

## VPN checklist (spec area 9.4, `--client codex-cli --area 9`)

Only on a machine inside a VPN-only customer network; elsewhere record each
`skipped` with `not on a VPN-only network`. Use the Codex CLI with the same
isolated environment (`env $A_ENV codex ...`).

| Step | Action | Pass when |
|---|---|---|
| D.V1 | Disconnect the VPN; run `agnesA status` and `env $A_ENV codex exec --skip-git-repo-check "Reply OK"` in `$WS`. Reconnect; run both again. | Disconnected: a readable "cannot reach" error, no crash or hang over 60 s. Reconnected: both succeed without re-onboarding. |
| D.V2 | `dscacheutil -q host -a name <instance host>` and `agnesA doctor --json`. | The instance resolves through internal DNS; doctor is green. |
| D.V3 | `curl -v "$AGNES_RC_URL/api/health" 2>&1 \| grep issuer`; then `agnesA status` and a Codex model call. | With corporate TLS interception, the Agnes CLI and Codex both succeed (trusting the corporate CA, e.g. via `SSL_CERT_FILE`); the issuer seen is recorded in the note. |
| D.V4 | In a Codex turn in `$WS`, ask it to run `agnes catalog --json`. | The command runs inside the Codex sandbox and reaches the internally resolved instance through the sandbox proxy. |
| D.V5 | `env $A_ENV codex exec --skip-git-repo-check -m gpt-6-luna "Reply OK"`. | The model provider is reachable through the VPN. |

Record each, for example:

```bash
python -m tests.remote.codex.record_manual --scenario D.V1 --area 9 --client codex-cli --state passed \
  --note "disconnect: readable error in 4 s; reconnect: ok" --evidence "$RC/evidence/dv1.txt"
```

## Where results go

`record_manual` appends to `tests/remote/codex/.results/results.json` (or
`$AGNES_RC_CODEX_RESULTS`) with id `manual::<client>::<scenario>`. Recording
the same scenario again replaces its row; the automated suite keeps manual rows
when it rewrites the file.
