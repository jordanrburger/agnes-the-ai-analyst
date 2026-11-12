# Personal Knowledge Repository

A person keeps a private git copy of their Scout vault in Agnes: they create
it, push to and fetch from `/knowledge-repository.git` with their own token,
and add Local-Only Paths that a push may never touch, on top of Scout's machine
plumbing, which never reaches Agnes. Personal notes and the inbox sync. Admins see counts and
sizes and can erase one, never read it.

## Sub-features

- `kr-create` creates the repository for a person in the rollout groups.
- `kr-push` pushes with a real git client; refused pushes show the named code.
- `kr-local-only` edits the Local-Only Paths; covered files leave `main` in a server commit.
- `kr-admin` lists counts and erases one person's repository.
- `kr-isolation` refuses agent and service-account tokens on the git route.
- `kr-search` searches, reads and follows backlinks in the owner's index (CLI, REST, MCP).
- `kr-session` claims the owner's own conversation private on the first read and refuses any other.
- `kr-withheld` withholds a repository-marked conversation from admin transcript routes.
- `kr-shared` lets a named non-admin reader list, search and read a colleague's shared notes (switch `knowledge_repository_sharing`, with `federation.enabled` and `federation_defaults` in a pushed `.scout-state/privacy-policy.json`); links to unshared notes read as their text; an admin who is not named, a paused admin and view-as get nothing.
- `kr-capture` reads changed pages into the owner's personal notes after a push (at most `capture_max_per_run`), retires notes whose page is deleted or no longer says them, and runs the owner's backfill; repository notes reach only the owner's Private Sessions.

## How to get to it (user POV)

- `agnes knowledge-repo create|status|delete`, `agnes knowledge-repo local-only list|add|remove`.
- `agnes knowledge-repo search|read|links`; MCP `knowledge_repository_search|read|links`.
- `agnes knowledge-repo capture status|backfill` (switch `knowledge_repository_capture`). Model-free: point `ai` at an OpenAI-compatible stub answering by `response_format.json_schema.name` (`repository_capture_extract`, `repository_capture_gate`, `memory_check_grade`) and set `AGNES_LLM_BASE_URL_HOST_ALLOWLIST` before launch. The first capture run after the switch goes on only sets the baseline when the repository was never indexed before; pages from before it are read by the backfill.
- `git clone <server>/knowledge-repository.git` with the personal access token as the password.
- `agnes admin knowledge-repo list`, `agnes admin user knowledge-repo erase <user id> --yes`.
- No web page.

## Driving it with the browser pane and cli

Preconditions:

- `doctor: OK`. Turn it on: `curl -X POST http://127.0.0.1:9100/api/admin/server-config -H 'Content-Type: application/json' -d '{"sections":{"knowledge_repository":{"enabled":true,"include_groups":["Scouts"]}}}'`
  answers `"sections_effect":{"knowledge_repository":"live"}`.
- `cli admin group create Scouts` and `cli admin group add-member Scouts dev@localhost`.
- git reads the token from a credential helper, never the URL:
  `git -c credential.helper= -c 'credential.helper=!f() { echo username=x; echo "password=$KR_TOKEN"; }; f' …`
  with `KR_TOKEN` set from `<run dir>/state/cli.token`.

- **Create.** `cli knowledge-repo create` prints `Created your Personal Knowledge Repository.`,
  the clone address and `Local-Only Paths: none` (the plumbing list shows under
  `local-only list` as `Always local`). Outside the group it prints
  `knowledge_repository_not_available (HTTP 403)`.
- **Push.** Clone, add `knowledge-base/people/jana.md` and `knowledge-base/personal/vet.md`,
  commit, `git push origin HEAD:main`: `* [new branch] HEAD -> main`.
  `cli knowledge-repo status` shows the head SHA.
- **Refusals.** A commit adding `.scout-cache/run.json` is
  `! [remote rejected] HEAD -> main (local_only_path_pushed .scout-cache/)`; after
  `cli knowledge-repo local-only add trading/`, so is one adding `trading/a.md`;
  a `notes/.env` file is `secret_file_pushed` (a root `.env` is plumbing: `local_only_path_pushed`); a tag or a force-push is
  `repository_ref_refused`. A fresh clone holds none of them.
- **Local-Only edit.** `cli knowledge-repo local-only add knowledge-base/projects/`
  prints the list and `Removed 1 file(s)…`; a fresh clone's log has a commit by
  `Agnes <noreply@agnes.invalid>` and no file under that folder.
- **Other credentials.** Mint an agent token (`POST /api/v1/agents`, then
  `POST /api/v1/agents/<id>/tokens`) and a service-account token
  (`POST /api/admin/service-accounts`, then `…/<id>/tokens`); `git ls-remote`
  with either answers `repository … not found`.
- **Admin.** `cli admin knowledge-repo list` shows the owner id, size and last
  push and no path; `cli admin user knowledge-repo erase <id> --yes` removes the
  bare repository under `state/data/knowledge-repositories/`.
- **Audit.** `psql -h 127.0.0.1 -p 55100 -U agnes -d agnes -c "select action, params from audit_log where action like 'knowledge_repository.%'"`:
  codes, SHAs and sizes, never a path.

- **Search.** After a push the `knowledge-repository-index` job runs in-process
  (`psql … -c "select status from jobs where kind='knowledge-repository-index'"` → `done`).
  `cli knowledge-repo search "vendor discount"` prints the note's path, section and a
  snippet labelled `(your repository)` and ends `source: server (lexical_only)`;
  `cli knowledge-repo links sam` lists the linking note under `Linked from:`;
  `cli knowledge-repo read <path>` prints the file. Push a
  `.scout-state/privacy-policy.json` with a `visibility_defaults` glob and the notes
  under it search as `[private]`.
- **Server commit.** `cli knowledge-repo local-only add <folder>/` removes the
  files from `main`; a few seconds later search no longer finds them.
- **MCP.** With the launch's `AGNES_MCP_INTERNAL_URL=http://127.0.0.1:<port>`, an
  MCP client on `/api/mcp/http/` or `/api/mcp/sse` with the CLI PAT lists the three
  `knowledge_repository_*` tools and they answer with fenced (untrusted) content.
- **Session boundary.** Needs real bearers, so start a second uvicorn on the same
  state without `LOCAL_DEV_MODE` (same `DATA_DIR`, `CONFIG_DIR`, `DATABASE_URL`,
  `TESTING=1`, another port, no `AGNES_ROLE`). Create two conversations on the dev
  instance: `curl -X POST /api/chat/sessions -d '{}'` (own default agent) and one on
  an agent another user owns (`POST /api/v1/agents`, `POST
  /api/admin/agents/<id>/transfer-ownership`, an `agent` grant to Everyone, then
  `{"agent_slug":"<agent id>"}`). Mint the tokens the runtime mints
  (`app.auth.access.mint_session_jwt`, `mint_agent_session_jwt`) and call
  `/api/me/knowledge-repository/search` on the second server: the other agent's
  conversation answers `403 session_not_private`; the own one answers the hits, and
  `chat_sessions.private_since` and `knowledge_repository_touched_at` are set.
- **Withheld.** On the second server with the PAT,
  `GET /api/admin/sessions/<user id>/chat-<id>.jsonl/transcript`, `/download`,
  `/api/admin/users/<user id>/sessions/chat-<id>.jsonl/download` and
  `POST /admin/chat/<id>/tail-ticket` answer `403 transcript_withheld` for the marked
  conversation; the tail ticket for an unmarked one is still issued.

## Gotchas

- The SSE and streamable MCP self-calls go to `AGNES_MCP_INTERNAL_URL`, default
  `http://localhost:8000`: without the override the tools call whatever runs there.
  `launch.sh` sets it to its own port; the second server of the session-boundary
  check needs `AGNES_MCP_INTERNAL_URL=http://127.0.0.1:<its port>` too.
- Under `LOCAL_DEV_MODE` every bearer is ignored, so a chat-session token reads as
  the owner outside chat and nothing is claimed: drive `kr-session` and `kr-withheld`
  on the second, non-dev server.

- Under `LOCAL_DEV_MODE` every REST call is `dev@localhost` whatever bearer it
  carries, so the REST refusals of agent tokens, service accounts and view-as
  cannot be shown here; `tests/db_pg/test_knowledge_repository_isolation_pg.py`
  proves them. The git route reads its own Basic credential, so its refusals are real.
- View-as cannot be entered locally: it binds to an `access_token` cookie that
  dev mode never issues.
- The user id is `account.id` in `GET /api/me/profile`.
- The launch is not reloaded on code changes: stop this run's uvicorn by its
  PID and relaunch with `AGNES_VERIFY_SKIP_WEB_BUILD=1`; the state is reused.
