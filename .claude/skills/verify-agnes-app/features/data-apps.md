# Data apps

A user with authoring access creates a hosted web app next to the data, or
links one that runs elsewhere, shares it with groups, and collects rows into
the app's own tables; the apps appear in the Library with a detail page.

## Sub-features

- `apps-link` catalogs an app that runs outside Agnes and shares it.
- `apps-create` creates a hosted app and its git repository.
- `apps-deploy` deploys a pushed commit to the runner (not drivable locally).
- `apps-tables` declares an app-owned table and appends rows to it.
- `apps-page` lists apps in the Library and opens the detail page.
- `apps-secret-card` sets an app's secret from the web chat through the
  `agent_secret_offer` card (`kind data_app_secret`).

## How to get to it (user POV)

- `/library?section=data_app` (`/apps` redirects there); a row opens
  `/apps/detail/<slug>`.
- `agnes app list|show|create|link|share|deploy|delete`, `agnes app tables …`.
- In chat, by asking Agnes to build an app (needs the docker chat provider and the
  runner).

## Driving it with the browser pane and cli

Preconditions:

- Data apps are an operator switch (`data_apps.enabled`), not an admin
  setting: `POST /api/admin/server-config` with `{"sections":{"data_apps":{"enabled":true}}}`
  answers `data_apps.enabled cannot be changed here`, and adding it to the
  run's base `instance.yaml` is not read until a restart. Launch in the
  background instead of through `preview_start`:
  `AGNES_DATA_APPS_ENABLED=true AGNES_VERIFY_SKIP_WEB_BUILD=1 nohup .claude/skills/verify-agnes-app/scripts/launch.sh >"$TMPDIR/agnes-verify-launch.log" 2>&1 &`
  (an exported `AGNES_*_ENABLED` switch reaches the app; skip the build only
  when a bundle exists), then wait for `launch: READY` in the log. Stop it
  with `scripts/cleanup.sh`, which kills the PID in `uvicorn.pid`.
- `doctor: OK`, and `curl http://127.0.0.1:9100/api/data-apps` answers `[]`
  (without the switch it answers `{"detail":"data_apps_disabled"}`).
- A group to share with, for example `cli admin group create verify-team`.

- **Link.** `cli app link verify-bi "Verify BI report" --url https://bi.example.com/report`
  prints `Linked: slug=verify-bi`. `cli app list` shows it as `linked`,
  state `linked`.
- **Share.** `cli app share verify-bi --group verify-team` prints
  `Visibility: shared` / `Shared with: verify-team`; `cli app share verify-bi`
  with no option reads the same back.
- **Create.** `cli app create verify-dash "Verify dashboard"` prints
  `Created: slug=verify-dash` and `Git URL: http://127.0.0.1:9100/data-apps.git/verify-dash`.
  `cli app show verify-dash` reads `Kind: hosted`, `State: not deployed`.
- **Push.** `cli app git-credential verify-dash` prints a clone URL with an
  embedded 24-hour credential; `git clone` it into the run dir, commit a file
  and `git push origin HEAD:main`. `git ls-remote origin` lists
  `refs/heads/main`.
- **Deploy (fails locally).** `cli app deploy verify-dash` exits 1 with
  `The data-app runner is unavailable right now.`; before any push it exits 1
  with `This app's repo has no commits yet`. `cli app show verify-dash` then
  reads `State: error`.
- **Tables.** `cli app tables declare verify-dash responses --column answer:VARCHAR`
  prints `Created responses (view=app_verify_dash_responses)`. `curl -X POST
  http://127.0.0.1:9100/api/data-apps/verify-dash/tables/responses/rows -H
  'Content-Type: application/json' -d '{"rows":[{"answer":"yes"}]}'` answers
  `"rows_written":1`. `cli app tables list verify-dash` shows `ROWS 1`, and
  `cli query "SELECT answer FROM app_verify_dash_responses"` returns `yes`.
- **Page.** Navigate to `http://127.0.0.1:9100/apps`; it lands on
  `/library?section=data_app` and `find "Verify dashboard"` returns
  `button "Sharing: Private. Change who can see Verify dashboard"` (the linked
  app reads `Sharing: Specific groups`). Clicking the name opens
  `/apps/detail/verify-dash` with the state, owner, sharing, the data
  identity form and `Failed to load logs: runner_unavailable`.
- **Delete.** `cli app delete verify-bi --yes` prints `Deleted: verify-bi`;
  `cli app list` no longer lists it.

- **Secret card in chat.** Needs a real chat turn (there is no stand-in engine): launch with `AGNES_VERIFY_ONLINE=1` (the model and the runner are outside the isolated instance), `AGNES_VERIFY_AUTH=real`, `AGNES_DATA_APPS_ENABLED=true`,
  an `ANTHROPIC_API_KEY`, a Fernet `AGNES_VAULT_KEY`, the `apps_runner` sidecar
  on the host (`uvicorn services.apps_runner.api:app` with `APPS_RUNNER_TOKEN`
  and `CHAT_SANDBOX_IMAGE_PREFIX=agnes-chat-sandbox`), `APPS_RUNNER_URL`,
  `AGNES_INTERNAL_URL=http://host.docker.internal:<port>`, `AGNES_CLI_DIST_DIR`
  (`uv build --wheel`) and a `chat` overlay in `$DATA_DIR/state/instance.yaml`
  (`provider: docker`, a built `agnes-chat-sandbox:*` image, a
  `docker_network` you created, `docker_egress_mode: open`). `cli app create
  hr-sync "HR directory sync"`, then in `/chat` ask for its `KBC_TOKEN`: the
  answer runs `data_app_secrets_list` and `agent_secret_offer` and shows
  `HR directory sync: KBC_TOKEN` / `Not set yet.` with `button "Open secure
  form"`. The form takes the token kind (service recommended), its owner and
  the value; Save toasts `KBC_TOKEN saved.` and offers `Deploy now` (or
  `Redeploy now` for a running app). `cli app secrets ls hr-sync` lists the
  name, `audit_log` has `data_app.secret_set` with `rotated`, `token_kind` and
  `token_owner`, and `pg_dump` of the database holds no line with the value.

## Gotchas

- `apps-deploy` is not drivable locally and is reported as failed: the
  runner is the `apps_runner` sidecar of the compose `apps` profile, which
  holds the Docker socket, and the verify launch does not start it. Deploy,
  logs, stop, wake and the app's own URL `/apps/<slug>/` all need it; the
  detail page shows `runner_unavailable` and the console logs connection
  errors. Verify those on a compose stack with the `apps` profile.
- `apps-create` without a runner still creates the git repository, so pushes
  and app-owned tables work; only the container side fails.
- The git credential URL holds a bearer token: keep it out of evidence files.
- The chat path (draft, preview pane, publish) needs both the docker chat provider
  and the runner; neither runs locally by default.
- The first chat sandbox start can be killed (`exit_code=137`, `crash 1 of 3`)
  under `docker_mem_limit: 1g` while the laptop is busy; the manager restarts
  it and the turn completes, a few minutes later.
- `Deploy now` on the secret card answers `This app has no code yet…` until a
  commit is pushed; the redeploy success path needs a deployable app.
