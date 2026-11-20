# Data app code tab — design

Date: 2026-11-20. Status: draft for review. A clickable prototype exists; its link
is in the tracking issue.

## Why

A hosted data app's code lives in a bare git repository on the instance
(`${DATA_DIR}/apps/git/<slug>.git`). Nothing in the web shows it. The app page's
**Code** section only mints a 24-hour push address. People who built an app in chat
cannot see what Agnes wrote, cannot check what changed before they publish, and
cannot fix one line without git. Developers who want to read an app have to clone it.

The person who asked for this wants three things at once: look into the code, see
the changes, and change it themselves, with the agent still beside them. They also
want no heavy new dependency in the Agnes codebase.

## Goals

- Read any text file of a hosted app's code in the web, at the draft or the live version.
- See what changed between the draft and the live version, per file and per line, and
  who changed it (Agnes or a person).
- Edit a file in the web and save it to the draft. The draft preview picks it up.
- Keep the agent beside the code: the chat that builds the app is the same chat that
  sees the person's edits, and a person can point the agent at selected lines.
- Publish the draft from the same place.

## Non-goals

- A full IDE: no terminal, no extensions, no running the app locally in the browser.
- Real-time co-editing of one file by several people.
- Editing apps whose code lives in an external repository (`repo_mode = external`).
  They get a link to that repository instead.

## Anti-goals (a failure even if it works)

- A second AI beside Agnes, with its own key, conversation and spend outside Agnes
  budgets and audit.
- A new heavy frontend dependency or a hosted editor service (on-prem parity, rule 1).
- Any path where a web edit reaches the live app without the draft → publish step.
- A preview that runs with a service account's grants.

## Approaches considered

| Approach | What it gives | Why not / why |
|---|---|---|
| **A. Code tab in the chat's app pane and on the app page** (chosen) | Tree, editor, changes and publish next to the Agnes chat. The AI is Agnes itself. | Chosen: no second AI, works on every instance, reuses CodeMirror 6 and `@codemirror/merge` that `@keboola/design` already ships. No terminal or extensions. |
| B. code-server or OpenVSCode Server with Cline, in the owner's Computer | A real VS Code with a terminal. | Only on instances with Computers. Its AI is a second one with its own key and spend. One server process per person. |
| C. Eclipse Theia with Theia AI and a custom agent that calls the Agnes agent API | An IDE whose chat talks to Agnes. | The largest build, and the browser deployment is less proven than the desktop app. |
| vscode.dev / github.dev | Microsoft-hosted VS Code. | Only opens GitHub or Azure repositories, never the instance's own git. Fails rule 1. |

The person reviewed a clickable prototype of A and asked for this design.

## The design

### Where it lives

1. **Chat.** The app preview pane (`web/src/features/chat/AppPreviewPane.tsx`, a docked
   `SidePanel`) gets tabs: **Preview**, **Code**, **Changes**. `SidePanel` already takes
   `tabs` (D37). The pane's bar shows the draft's state with the shared word
   "Unpublished changes" (D32), the live version, and **Publish**.
2. **App page.** The **Code** section of the data app detail page
   (`web/src/features/data-app-detail/pushAccess.tsx`) shows the same tree, editor and
   changes, with the push address and `agnes app git-credential` kept under it for git
   users. A **Discuss in Agnes** link opens the chat with the app in hand, as today.

Both use one feature component; neither builds its own tree, editor or diff.

### Which draft the code belongs to

- **In chat**, the Code and Changes tabs work on the draft the conversation is
  previewing. When the pane shows the live slug (no draft yet), the tabs are
  read-only at the live version and say that the first change starts a draft.
- **On the app page**, the tabs open the caller's own most recent draft of the app.
  With no draft, the page shows the live version read-only; the first **Save**
  creates the caller's draft (a new row, branch and `dev` deploy, as
  `POST /{slug}/drafts` does today) and says so.
- On both surfaces, other people's drafts and live open read-only through the draft
  switcher (next section).
- Routes take the draft's slug explicitly (`ref=<draft slug>`), never a bare "draft".

### What "live" is

Changes compare the draft against the **deployed commit** (`agnes-live`, what people
run), not `main`. When `main` has commits that were never deployed (a push through
the push address, or a rollback that moved `agnes-live` back), the Changes tab lists
them separately ("On main, not live: 2 commits"), and the Publish confirmation names
them, because publishing ships them too. Publish never refuses for this; it says it.

The comparison is three-dot: the draft against the commit where it last met live
(`git merge-base <draft> agnes-live`). While the draft contains live, that commit is
live itself. Once someone else publishes after the draft started, it stays the
draft's starting point, so their changes never show up as the person's own changes
reverted ("1 file changed since v4, where this draft started").

### When live moves on: update the draft (in scope, decided 2026-11-20)

Several people can have drafts of one app; when one of them publishes, the others'
drafts are **behind**: `main` has commits the draft branch does not contain.

- **Seeing it.** The pane's bar adds "Draft is behind live" next to the live
  version. Changes and the Code tab show a banner: "Live is now v5. Jana published
  'Use the brand colours and a shorter title' (3 files) after this draft started
  from v4", with **Update draft from v5**. The chat gets a system line when it
  happens while the pane is open.
- **Update draft** merges `main` into the draft branch on the server. Files only one
  side changed merge by themselves, line by line where both changed different parts
  of a file. When nothing conflicts, it writes one merge commit ("Updated the draft
  from live v5", both parents, author = caller), the preview restarts, and
  the banner goes.
- **Conflicts.** Where both sides changed the same lines, nothing is written. The
  Changes tab shows a panel: "Updating from v5: 1 file needs a decision. 2 files merge
  by themselves. Nothing changes in the draft until every file is decided." Each file
  shows the conflicting lines side by side (Your draft / Live v5 · Jana) and offers:
  - **Ask Agnes to resolve**: a chat turn in which the agent merges `main` into the
    draft in its sandbox, keeps both intents where it can, pushes to the draft
    branch and says per file what it kept; the change card and Undo work as for any
    turn.
  - **Keep mine** or **Take v5** for the whole file.
  - **Resolve on your computer**: the footer gives the git commands (`git pull`,
    `git merge main`, push to the draft branch) and **Clone…**; the git route's
    reload after a push closes the panel.
  - **Cancel update** leaves the draft as it was.
  When every file is decided, the merge commit is written with all decisions in it.
  A binary file, or a file one side deleted and the other changed, is always a
  decision, never merged by itself.
- **Publish waits for it.** While the draft is behind, Publish is disabled with
  "Update the draft from live v5 first". The merged result has to run in the draft's
  preview before it goes live: nobody has seen the two changes together until then.
  The publish route only fast-forwards `main` to the draft and answers 409
  `draft_behind` otherwise, so the agent's promote flow and the web share the rule.
- **Unsaved edits** block Update ("Save or discard your unsaved edits first"), as
  they block Publish.

### Other drafts, live, and comparing (in scope, decided 2026-11-20)

The words in the UI are "draft" and "live"; "branch" stays a git word, shown only
under Clone.

- **Draft switcher** in the pane's bar, next to the tabs: **Your draft ▾**. The menu,
  "Show the code of", lists your draft (its slug and unpublished file count), every
  other person's draft of the app (slug, changed files, last change, "read-only"),
  live (the deployed code, when it was published), and `main` when it has commits
  that were never deployed. The same switcher sits on the app page's Code section.
- **Another draft or live is read-only.** The button turns amber ("Jana's draft ·
  read-only"); the editor does not take input; Save, Discard, Revert, **+**,
  rename, delete and drop are gone; a note says "You are looking at Jana's draft.
  It is read-only; the preview and Publish stay on your draft." with **Back to your
  draft**. Changing someone else's draft goes through them, their chat, or git.
- **In chat**, the switcher changes only Code and Changes. Preview, Publish and the
  agent stay on the conversation's draft; when Agnes starts a turn the pane goes
  back to your draft.
- **Who sees what:** the list holds the drafts of this app the caller can read,
  which is everyone who can view the app, as git already serves every branch to
  them (see *Who can see and change code*).
- **Compare with ▾** sits in the Changes header and next to the editor's Changes
  toggle. Options, depending on what is shown:
  - where the draft started (the default for a draft);
  - live now, when it moved on since;
  - your draft, or another person's draft;
  - an earlier live version from Deployments (the default when looking at live).
- **Draft against draft** is a plain two-way diff: "3 files differ between your
  draft and Jana's draft". A file both drafts changed since they started is marked
  **Changed in both drafts**, with a note above the list: "Whoever publishes second
  updates their draft first and decides the lines you both changed." This shows a
  coming conflict before anyone publishes.
- Revert per block or file is offered only against where your own draft started;
  every other comparison is read-only. **Back to your changes** returns to the
  default.

### What a person can do

- **Read.** A file tree on the left, the open file on the right. Text files open in
  the design system's code editor (D14, D25), with the language from the extension
  (JS, Python, JSON, SQL; shell, nginx and ini-style config through CodeMirror's
  legacy modes). Binary files and files over the size limit show their name, size
  and why they do not open.
- **See changes.** A **Changes** toggle in the editor shows the file against the
  live version inline (`@codemirror/merge` unified view, deletions highlighted).
  Each changed block has **Revert**, which puts that block back as it is live. The
  **Changes** tab lists every file that differs from live with +/− line counts and
  who changed it, each expandable to its diff (`CodeBlock` with `compareTo`, or a
  read-only merge view), and the draft's commits since it branched, with their
  authors. Earlier versions are in **Deployments**, as today.
- **Edit.** Typing marks the file unsaved (tree dot, header "Unsaved changes ⌘S").
  **Save** (⌘S) writes one commit to the draft branch with the person as author.
  **Discard** drops unsaved edits. **Revert** on a file writes a commit that puts the
  live content back. A file the person is editing is never overwritten silently: a
  save whose base no longer matches the branch head for that file answers a conflict
  and the editor offers to reload the file.
- **Ask about code.** Selecting lines shows **Add to Agnes context**, which attaches
  the path, the line range and the text to the chat composer as a removable chip; the
  question is asked in the one chat input, never a separate box. The context kind
  `code` is its own kind, separate from `data_app` (PR #7914, which adds asking about
  a running app).
- **Add files and folders** (decided 2026-11-20). A **+** in the tree's header
  offers New file, New folder, Upload files and Upload folder, and the same items
  sit in a folder row's ⋯.
  - *New file* opens a name field in the tree, prefilled with the chosen folder
    (`public/`); Enter creates an empty file, opens it marked new (A) and unsaved, and
    Save commits it. *New folder* asks for the first file inside it, because git
    keeps no empty folders.
  - *Upload* takes files or a whole folder, chosen in the browser's picker or dropped
    from the computer onto the tree (on the root or on a folder row). Before anything
    is written, an **Add to draft** dialog lists every path with New or Replaces, the
    size, and what is skipped and why: `node_modules/`, `.git/`, `.DS_Store`,
    anything over the limits, and `.env` files ("Put secrets in Variables & secrets,
    not in code"). **Add N files** writes them all as one commit; the preview
    restarts, and Agnes sees the upload in her next turn as she sees an edit.
  - Images, fonts and other binary files upload too. They are not edited in the
    browser; the editor shows an image's preview, or the name and size.
- **Rename, move and delete** from a row's ⋯ (a folder renames or deletes with
  everything in it). Each is one commit; deleting asks first and names how many
  files go. Changes lists a deleted file as D, and Revert brings it back.
- **Publish.** **Publish** asks once, naming the number of changed files, the next
  version, the audience and any commits on `main` that were never deployed, then
  does what the chat agent's promote flow does today
  (`agnes-data-apps-extras/references/promote-flow.md`): close the draft preview,
  merge the draft branch into `main`, deploy the app, and delete the draft (which
  purges its tables and files). It is disabled, with the reason, while there are no
  changes, while there are unsaved edits, while the agent is working, or while the
  draft is behind live (see below).

### The agent beside the code

- The chat agent keeps working the way it does now: it clones the app's repo through
  the credential-free relay, commits to the draft branch, pushes and deploys the
  draft in `dev` mode.
- **No stored link between a draft and a conversation.** Nothing records which
  conversation owns a draft, and this work adds nothing: several conversations, a
  git user and the app page may all write to one draft. Safety comes from the
  stale-base check on every save (`update-ref` with the old value) and from git's
  non-fast-forward refusal on pushes, not from a lock.
- **While a turn runs** in the chat pane's own conversation, that pane's Code tab is
  read-only and says Agnes is working; the chat client knows its own turn. Files the
  agent pushes update in the editor, with the changes view on. The app page has no
  lock; a save that lands on a moved head gets the conflict and a reload.
- **Unsaved edits are saved first.** Sending a message while the pane has unsaved
  edits saves them to the draft before the turn starts and says so in the chat.
- **The agent sees the person's edits.** Agent commits carry the Agnes author
  identity the chat runner sets; any other author's commits on the draft branch since
  the agent's last commit are summarised into the next turn's context ("Ana changed
  `public/app.js` (+1 −1)"), and the data-app skill tells the agent to pull before it
  edits. A push rejected as non-fast-forward is pulled, rebased and retried.
- **The change card and Undo are new in this work.** The chat client reads the
  draft head when a turn starts and when it ends, and shows a card with the files
  and +/− between the two (`GET …/code/changes?base=<start>&head=<end>`), with
  **Review changes** and **Undo**. Undo writes one commit that restores those files to
  their start content, skipping any file changed after the turn and saying which.
  The card is not stored; after a reload the draft's history in Changes covers it.

### Preview

The preview is the draft's own container, as today: a registry row with `is_draft`,
deployed in `dev` mode, cloning the parent's repository at the draft branch, served
at its own slug behind the same ingress and RBAC.

**Getting a save into the preview.** Every save restarts the draft: **Save** (and a
push to the draft branch) redeploys the draft, and the Preview tab shows "Restarting
the draft" until it serves again. A save while the draft is already deploying waits
for that deploy and then restarts once, so the preview never stays on an older
commit; an explicit `deploy` of the draft waits for a restart in progress instead of
answering `operation_in_progress`. A draft that is not running is not started by a
save (the response says `reload: "none"`).

Hot reload through the runtime's dev mode (`KBC_APP_MODE=dev`, which polls the draft
branch) is off in v1: it could not be checked against the runtime image, and the
dashboard scaffold's dev config does not rebuild its compiled output, so a hot-reloaded
preview would not change after a save. The builder templates keep their
`keboola-config/supervisord-dev/` files; turning dev mode on is a follow-up after a
runtime check on a test instance.

**Framing.** The draft preview does not depend on #7914's security headers: proxied
app responses carry no `frame-ancestors` today, so the chat pane frames drafts
already. After #7914 an app on its own subdomain may be framed only by the main
origin, where the chat pane runs; a draft slug is a single DNS label, so #7914's
own-origin check covers it.

**What a draft is not** (unchanged rules the preview must show plainly):

| | Live app | Draft preview |
|---|---|---|
| Data identity | owner, viewer or a service account | owner or viewer; never a service account (it reads as the app's owner instead) |
| Jobs (`agnes-config/jobs.json`) | scheduled and runnable | not run; a dev deploy skips jobs |
| App-owned tables | `app_<slug>_<table>` | the draft's own namespace, empty at first, purged with the draft |
| App-owned files | the app's files | the draft's own, empty at first |
| Secrets and variables | the app's | the draft's own, empty at first; **Copy from live** fills them on request |

**Service-account and job apps.** For an app that runs as a service account, or
whose work is a job rather than a page (a nightly sync), the page preview cannot
show the real behaviour: the draft reads as the app's owner, runs no scheduled jobs,
has no secrets at first and writes to its own empty tables. The Preview tab for such
an app says so ("Preview reads data as Ana Novák, the app's owner. Live runs as
sync-hr."), shows the draft's **Logs**, and lists the draft's jobs with **Run in
draft**.

### Copy from live (decided 2026-11-20)

A new draft keeps starting with no variables and no secrets (today `create_draft`
copies neither). The person fills them on purpose:

- When the live app has variables or secrets the draft lacks, the Preview tab says
  how many ("The live app has 2 variables and 3 secrets this draft doesn't") with
  **Copy from live**. The same action sits in the draft's **Variables & secrets**.
- **Copy from live** opens a dialog listing the missing names, all ticked, variables
  and secrets in separate groups, with each secret's last-changed time and never its
  value. The secrets group carries the warning: "A draft job or page that uses these
  writes to the real systems they open." The person unticks any secret to type a test
  value instead. Names the draft already has are left alone.
- Copying never sends a value to the browser: the server decrypts the parent's blob
  and writes the chosen names into the draft's own blob.
- The chat agent cannot copy secrets; it can tell the person the action exists.

### Run a job once in the draft (in scope, decided 2026-11-20)

- **What runs.** The job's command from `agnes-config/jobs.json` at the draft's
  head commit, in a job container built the way a live run is (`build_job_spec`),
  cloning the parent app's repository at that commit. The draft's jobs are read from
  the draft head on request; they are never registered for scheduling, and a
  `schedule` in the draft's file is shown as "applies after publish".
- **As whom.** The draft's runtime identity: the app's owner (drafts are owned by the
  parent's owner), never a service account. The run's token is scoped to the draft's
  slug, so its app-owned tables and files are the draft's own; catalog reads use the
  owner's grants. This is the same authority the draft's container already has.
- **What it can still do for real.** Anything the job sends outside Agnes (an API, a
  webhook, a Power BI or Slack write) happens for real, with whatever secrets the
  draft holds. Every draft run therefore:
  - asks once before it starts, naming the job and saying that outside writes are real;
  - gets the platform-owned app variable `AGNES_RUN_MODE=draft` (beside the existing
    `AGNES_JOB_SHA` and `AGNES_JOB_COMMAND`; a live run gets `AGNES_RUN_MODE=live`),
    and the data-app builder skill tells the agent to skip or redirect outside writes
    when it is `draft`.
- **Limits.** The jobs switch, `starts_allowed`, the job's timeout and one running
  run per job per draft apply as for live runs.
- **Output.** The run is recorded in the existing job-run store under the draft's
  app id (purged with the draft) with status, exit code, the log tail and the
  summary, shown in the Preview tab. The chat agent can start a draft run through the
  existing MCP tool `data_app_job_run` with the draft's slug and read the result, so
  it can test a sync it just wrote.
- **Server changes.** `GET /{slug}/jobs` and `POST /{slug}/jobs/{name}/runs` accept a
  draft slug: for a draft, the job comes from the draft head's `jobs.json`
  (`_read_jobs_file` against the parent's repository) instead of the registered
  jobs; the deployed and running checks become "the draft has a head commit"; the
  identity re-check before start uses the draft's identity without `schedulable`;
  the clone URL and the container git token use the parent's slug. The audit action
  is the existing job-run action with `draft: true` in its params.

### Who can see and change code

- Owner, collaborator and admin: read, edit, publish (as the push address works
  today; an admin's edit on someone else's app is audited and shows as the admin).
- Someone the app is only shared with: today git already lets them clone and pull
  the app's repository (`app/api/data_apps_git.py` grants read to anyone who can
  view the app). The web follows git: they get Code and Changes read-only, with no
  edit, upload, publish or job runs. (A call to check: the alternative is to narrow
  git read to editors, which changes what shared people can do today.)

### Working from your own computer

The repository is a normal git remote, and the web and a local clone stay in step.

- **Address:** `https://<instance>/data-apps.git/<slug>`. Git asks for a password:
  either a personal access token (Settings → API & CLI → Personal access tokens),
  kept in the git credential helper, or the 24-hour push address from **Get push
  address** or `agnes app git-credential <slug>`, which carries its own credential.
- **Who:** anyone who can view the app may clone and pull; owner, collaborators and
  admins with app authoring may push.
- **Branches:** `main` is what Publish deploys; each draft has its own branch;
  `agnes-live` marks the deployed commit and only a deploy moves it.
- **Round trip:** commits saved in the web arrive with `git pull`; a commit pushed to
  a draft's branch shows up in the Code tab, Changes and the preview the way a web
  save does (the git route triggers the same restart); a push to `main`
  shows in Changes as "On main, not live" until someone publishes.
- **Two changes on the git route:** it refuses pushes to `agnes-live` (today nothing
  refuses them, so a push there would reach the app at its next restart without a
  deploy, its check or its audit), and after a push to a draft branch it reloads
  that draft. The Code tab's header has **Clone**, which shows the commands for the
  draft's branch and the credential choices.
- An external-repo app: the Code tab names the repository and links to it.
- A linked app: no Code tab; nothing runs here.

### Relation to #7914 (agents read apps, apps open in Agnes)

#7914 changes the same places (the app detail page, its new `/apps/view/{slug}` page
with an Ask bar, the chat context kinds, shared registries and docs) but adds
different abilities. The two do not exclude each other. #7914 merges first and this
work rebases onto it; nothing in #7914 is replaced.

### Server surface

New routes under `/api/data-apps/{slug}/code` (rule 7 gates, rule 8 surfaces):

| Route | Does | Gate | Audit |
|---|---|---|---|
| `GET …/code/tree?ref=&base=` | paths, sizes, binary flag, status against `base` (default: where the draft started, or live) | anyone who can view the app, as git (see *Who can see and change code*) | read posture, `data_app.code.read` with the refs |
| `GET …/code/file?path=&ref=` | text content, or `too_large` / `binary` | same | `data_app.code.read` |
| `POST …/code/commit` (multipart) `{base, message, changes: [put path+content \| delete path \| move from→to]}` | one commit on the draft branch for any number of changes (a save, a new file, an upload of a whole folder, a rename, a delete), author = caller; 409 when a touched path changed since `base`; refuses `.git/` paths, `..`, absolute paths and `.env` files, and anything over the upload limits | same plus `data_app_authoring` | `data_app.code.save` with the counts |
| `GET …/code/changes?base=&head=` | changed files with +/− and authors against the merge base, the commits between, commits on `main` that were never deployed, and `behind`: the `main` commits the draft lacks (count, version, who, message) | same as read | `data_app.code.read` |
| `POST …/code/update` `{base, main, resolutions?: {path: mine \| theirs \| content}}` | merge `main` into the draft branch without a worktree (`git merge-tree --write-tree`); clean → one merge commit; conflicts without resolutions → 409 with each conflicting path and its lines from both sides, nothing written; with resolutions for every conflict → the merge commit; 409 when the draft or `main` moved since `base`/`main` | same as commit | `data_app.code.update` with the counts |
| `POST …/drafts/{draft}/publish` | fast-forward `main` to the draft branch (409 `draft_behind` when `main` is not an ancestor of the draft), deploy prod, delete the draft | same as deploy | the deploy's own action |
| `POST /api/data-apps/{draft}/secrets/copy-from-live` `{variables, secrets}` | copy the named variables and secrets from the parent app into the draft; names the draft has are skipped; values never returned | app editor of the draft and of its parent; refused for a non-draft | new action `data_app.secrets_copy` with the names and the parent slug |

`ref`, `base` and `head` are a draft slug of this app, `live` (the deployed commit),
`main`, `deployment:<id>` (the commit a Deployments row records) or a commit sha of
this app's repository. `code/changes` without `base` compares three-dot against
where the draft started; with an explicit `base` it is a plain two-way diff, which
is what the switcher's comparisons use. The switcher's list comes from data the app
page already reads: the app's `drafts` and its Deployments. No route is added for
switching or comparing.
Reads go through `git ls-tree` and `git cat-file` (`src/data_apps/git_repos.py`
already has `read_tree`, `read_blob` and `blob_size`); writes through
`git hash-object`, `mktree`, `commit-tree` and `update-ref` with the old value, so a
concurrent push makes the save fail instead of being lost. Every path is validated
against the tree; no route takes a filesystem path.

Upload limits are `instance.yaml` keys read on every call (rule 5): the largest file,
the largest upload and the most files per upload (the builder proposes values; the
prototype used 5 MB, 25 MB and 500).

The git route (`app/api/data_apps_git.py`) refuses a push that moves
`refs/heads/agnes-live`, and after a push to a draft's branch reloads that draft.

CLI: `agnes app code ls|show <slug> [--ref …]`, `agnes app code diff <slug> [--base …]
[--head …]`, `agnes app code put <slug> <local path>…
[--to <folder>]` (files or whole folders, one commit),
`agnes app code update <draft> [--take mine|live <path>]…` and
`agnes app secrets copy-from-live <draft> [--name …]`. MCP: read tools
`data_app_code_tree`, `data_app_code_read`, `data_app_code_diff`. The code write and
update routes are exempt from MCP with a reason (agents write through git), and the copy route is
exempt because vault and credential writes are never MCP-exposed, per
`tests/test_mcp_tool_parity.py`. Docs: `docs/api-reference.md`,
`app/user_docs/data-apps.md` (the Code section and the preview table above), a
`changelog.d` fragment.

### Frontend pieces

- Tabs and bar: `SidePanel` `tabs` and `bar` (D37). Status words from `statusWords.ts`.
- Tree: `ContentsTree` (it already has `onSelect`, a current item and `changed`
  dots); M/A marks may need a small extension of it (D47: extend, not a new pattern).
- Editor: the design system's code editor from `@keboola/design/editors`, as
  `CodeField` uses it; the merge view from `@codemirror/merge`, already in the lockfile
  at 6.12.2 through the design system. No new npm dependency.
- Changes list: `CodeBlock` `compareTo` for collapsed diffs; `ActivityList` rows for
  the history.
- Times through `Timestamp` / `moment.ts`; counts through the plural helper.

## Constraints

- Rule 1: no hosted editor, nothing outside the instance.
- Rule 4: app-state stays in git and the existing Postgres tables; no new table is
  expected. If commit authorship for web saves needs a mapping table, it is
  Postgres-only.
- Rule 6: file paths and content are untrusted input (path traversal, NUL bytes,
  size); content is never rendered as HTML.
- Rule 11: one archetype per page; the pane and the app page compose patterns.
- Rule 19: ships with `data_apps.enabled`; no separate switch unless the builder
  finds an operational reason.

## Decisions taken by the requester

- **Run a job once in the draft** is in this work (2026-11-20).
- **Secrets in drafts:** drafts start empty; the person copies from live with
  **Copy from live**, with the outside-writes warning (2026-11-20). Rejected:
  copying every secret into each new draft automatically, which would give every
  draft live keys without anyone choosing it.
- **Files and folders from the web** are in this work: new file, new folder, upload
  of files and whole folders, rename, move and delete (2026-11-20).
- **Update the draft from live** with conflict decisions (Ask Agnes, Keep mine, Take
  live, or on your computer) is in this work (2026-11-20).
- **Switching between drafts and live, and comparing any two of them** (draft against
  draft, against live, against an earlier version) is in this work (2026-11-20).

No decision is open.

## Calls made in this design (for the requester to check)

- One draft per person per app; the app page opens the caller's own, others open
  read-only through the draft switcher; the first Save there creates the caller's
  draft.
- "Live" is the deployed commit; undeployed commits on `main` are shown, never
  silently published.
- Publish keeps today's promote flow, including deleting the draft.
- No stored draft-to-conversation link; concurrency is handled by stale-base checks.
- The change card and Undo are built here, from draft heads at turn start and end,
  and are not stored.
- Every save restarts the draft; hot reload through the runtime's dev mode is a
  follow-up after a runtime check.
- A draft job run uses the draft's identity (the app's owner), the draft's slug for
  tables and files, no schedules, a confirmation and `AGNES_RUN_MODE=draft`.
- **Copy from live** covers plain variables as well as secrets, since a new draft has
  neither; only the secrets carry the warning.
- One route, `POST …/code/commit`, carries every web change, so a folder upload or a
  rename is one commit like a save.
- `.env` files are refused in uploads and saves; secrets go to Variables & secrets.
- People the app is shared with read Code and Changes, because git already lets
  them clone it.
- The git route refuses pushes to `agnes-live` and reloads a draft after a push to
  its branch.
- A behind draft cannot be published until it is updated; the publish route only
  fast-forwards. Publish does not merge on its own, so the combined code always runs
  in a preview first.
- Changes compare against the merge base of the draft and live, not live's head.
- Drafts made from the web take the person's handle as the branch (`zs`, then
  `zs-2` if taken) instead of the API's default `init`: today two people's default
  drafts both become `<app>--init` and the second one fails with 409 `slug_exists`.
- Conflicts are decided per file (Keep mine, Take live, Agnes or git); a line-level
  editor for picking hunks is left out of v1.
- Other people's drafts are read-only in the web for everyone, collaborators and
  admins included, although git lets collaborators push to them; one draft per
  person stays the web's model.
- In chat the switcher changes Code and Changes only; Preview, Publish and the
  agent stay on the conversation's draft.
- "Changed in both drafts" counts files both drafts changed since where each
  started; it is a hint, the real decision happens at Update.
- Deployments have no version number (a row records its commit and time), so the
  web names a live version by when it was deployed and its short commit ("Live,
  deployed 2 days ago (a1b2c3d)"). The prototype's "v4" and "v5" are illustrations.

## Left to the builder

- File size limit for opening a file (about 512 KB) and the tree size limit.
- The upload limit values.
- Folder drop reads through `DataTransferItem.webkitGetAsEntry`, the picker through
  `<input webkitdirectory>`; both keep relative paths under the target folder.
- How the turn-summary of a person's edits reaches the agent (session context vs a
  system message).
- The exact split of the pane on narrow screens (the prototype switches Chat and
  App below 900 px).
- `git merge-tree --write-tree` needs git 2.38 or newer; the builder checks the
  image's git, or merges in a temporary worktree if it is older.
- How the pane learns that live moved while it is open (poll `code/changes` on focus,
  or the existing app events).
