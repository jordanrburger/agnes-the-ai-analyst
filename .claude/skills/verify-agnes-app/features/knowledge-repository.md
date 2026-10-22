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

## How to get to it (user POV)

- `agnes knowledge-repo create|status|delete`, `agnes knowledge-repo local-only list|add|remove`.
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

## Gotchas

- Under `LOCAL_DEV_MODE` every REST call is `dev@localhost` whatever bearer it
  carries, so the REST refusals of agent tokens, service accounts and view-as
  cannot be shown here; `tests/db_pg/test_knowledge_repository_isolation_pg.py`
  proves them. The git route reads its own Basic credential, so its refusals are real.
- View-as cannot be entered locally: it binds to an `access_token` cookie that
  dev mode never issues.
- The user id is `account.id` in `GET /api/me/profile`.
- The launch is not reloaded on code changes: stop this run's uvicorn by its
  PID and relaunch with `AGNES_VERIFY_SKIP_WEB_BUILD=1`; the state is reused.
