# Data app Code tab Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Read, edit, compare and publish a hosted data app's code in the web (chat app pane and app page), with the Agnes chat as the only AI beside it.

**Architecture:** A git plumbing layer (`src/data_apps/code_store.py`) reads trees, blobs and diffs from the app's bare repo and writes commits and merges without a worktree, guarded by `update-ref <new> <old>`. New REST routes in `app/api/data_apps_code.py` expose it with CLI and MCP twins. One React feature (`web/src/features/data-app-code/`) renders tree, editor and changes, mounted in the chat's `AppPreviewPane` (as SidePanel tabs) and in the app page's Code section.

**Tech Stack:** FastAPI, git ≥ 2.38 plumbing (`merge-tree --write-tree`), Typer CLI, MCP `progressive_tool`, React + TanStack Query, `@keboola/design/editors` `CodeEditor`.

**Spec:** `docs/superpowers/specs/2026-11-20-data-app-code-tab-design.md` (TEAG-2358, PR keboola/agnes-the-ai-analyst#7932).

## Global Constraints

- No new npm package and no new database table (spec: "0 new npm packages", "no new table is expected").
- Rule 1: nothing outside the instance; no hosted editor.
- Rule 2: no comments, TODOs or commented-out code in added lines; the why goes in the PR.
- Rule 3: one fragment `changelog.d/teag-2358-data-app-code-tab.md`.
- Rule 5: limits are `instance.yaml` keys under `data_apps:` read on every call, with defaults in `_CONFIG_DEFAULTS` (`app/api/data_apps.py:196`) and documented in `config/instance.yaml.example`:
  `code_open_max_bytes: 524288`, `code_tree_max_entries: 5000`, `code_upload_max_file_bytes: 5242880`, `code_upload_max_bytes: 26214400`, `code_upload_max_files: 500`.
- Rule 6: every path is untrusted: refuse `..` segments, absolute paths, NUL, a `.git` segment, and `.env` / `.env.*` names; content is never rendered as HTML.
- Rule 7: every new route has an explicit gate and a posture entry in `src/audit_posture.py`.
- Rule 8: each new route lands with its CLI command, MCP tool or exemption, `docs/api-reference.md` bullet, OpenAPI snapshot and `web/src/api/schema.d.ts` (`make update-openapi-snapshot`) in the same task.
- Rule 11 / D14: pages compose `web/src/patterns/`; the editor is the design system's `CodeEditor` from `@keboola/design/editors`.
- Rule 17: user-facing words are "draft", "live", "publish"; "branch" appears only under Clone.
- Rule 19: everything ships behind the existing `data_apps.enabled`; no new switch.
- Web edits never reach live without draft → publish: write routes refuse a non-draft slug with 409 `not_a_draft`.
- Route handlers that touch repositories are plain `def` (the `check_async_route_blocking_repo` sync-map check blocks `async def` ones).
- Agent identity in git: `AGENT_GIT_NAME = "Agnes"`, `AGENT_GIT_EMAIL = "agent@agnes.invalid"` (defined once in `src/data_apps/code_store.py`).
- `UI_SURFACE` in `tests/test_data_apps_surface_parity.py`: a route's row says `exempt: the control lands in Task N of the TEAG-2358 plan` until the web task that adds its control replaces it with the component path.
- Copy pinned by the spec: "Unpublished changes", "Draft is behind live", "Changed in both drafts", "Restarting the draft", "Put secrets in Variables & secrets, not in code", "A draft job or page that uses these writes to the real systems they open.", "Whoever publishes second updates their draft first and decides the lines you both changed.", "You are looking at {who}'s draft. It is read-only; the preview and Publish stay on your draft."

## Where the plan departs from the spec (confirm before Task 1)

Facts the spec assumed that the code does not have, with the call this plan makes:

1. **No deployment version numbers exist** (`data_app_deployments` stores `sha`, `started_at`; the UI shows `shortSha`). The prototype's "v4 / v5" labels become "Live, deployed 2 days ago (`a1b2c3d`)", and the ref grammar's `v<N>` becomes `deployment:<id>`. The spec's ref line is updated in the same commit as this plan.
2. **Revert per block is not available in the design system editor.** `CodeEditor` shows the inline diff (`previousValue`) but turns merge controls off, and D14 allows a new editor dependency "only if those cannot do the job". v1 ships Revert per file and per changed file in Changes; Revert per block becomes a design-system change (a `mergeControls` option on `CodeEditor`), tracked in the PR description. The alternative is adding `@codemirror/merge`, `state` and `view` as direct dependencies pinned to the lockfile's versions with a feature-owned editor.
3. **The turn's change card and the "live moved" line live in the app pane, not in the transcript.** The transcript has no per-turn or client-side slot; the pane shows "Agnes changed N files in her last turn · Review changes · Undo" above Code and Changes, and the behind note covers the spec's chat line.
4. **`create_draft` does not deploy.** The web's first Save calls `POST /{slug}/drafts` then `POST /{draft}/deploy {"mode":"dev"}`.

## Review Focus

1. A file saved from the web keeps its CRLF line endings and its missing final newline; only the edited lines change (Task 4: `test_put_keeps_crlf_and_missing_final_newline`).
2. Paths like `../x`, `/etc/passwd`, `a/.git/config`, `a\x00b`, `.env.local` are refused on every read and write route with 400 `invalid_path` / `env_file_refused` (Task 2: `test_file_refuses_unsafe_paths`, Task 5: `test_commit_refuses_unsafe_paths`).
3. Two people save on the same base: the second save fails only if it touches a path the first changed, and names it (Task 5: `test_commit_on_moved_head_conflicts_only_on_touched_paths`).
4. A repo with thousands of files (a committed `node_modules`) lists at most `code_tree_max_entries` entries and says it was cut (Task 1: `test_tree_truncates_at_max_entries`; Task 3 shows "Showing the first 5,000 files").
5. The draft open in a pane is published or deleted by someone else: the pane says "This draft was published or removed" and offers live instead of failing on every request (Task 6: `it('says the draft is gone when the tree answers 404')`).

## Delivery

- Branch `zs/data-apps-code-location-e35943`, PR #7932 (draft). One PR for the whole task (CLAUDE.md, *Landing a PR*).
- Combined mode (CLAUDE.local.md): per task, run only the tests the task names plus `ruff` (web: `pnpm --dir web exec vitest run <files>`, `tsc`, `oxfmt`, `eslint`). Per-task review only for the logic tasks 2, 5, 9, 11, 12, 13, 16, 17. One local gate before the first code push (Task 19).
- After Tasks 3, 8 and 14: run the app locally (`verify-agnes-app` skill) and click the milestone through; after Task 8 also deploy the branch to the zs-test instance so the owner sees the pane early.

---

## Milestone 1 — Read the code

### Task 1: Git read layer

**Files:**
- Create: `src/data_apps/code_store.py`
- Test: `tests/test_data_app_code_store.py`

**Interfaces:**
- Consumes: `repo_path(slug) -> Path`, `resolve_ref(slug, ref) -> str | None`, `LIVE_REF` (`src/data_apps/git_repos.py`); `git(path, *args, input=None, env=None)` (`src/knowledge_repository/storage.py:41`).
- Produces (all `repo_slug` is the bare repo's owner: the parent's slug for a draft):
  - `AGENT_GIT_NAME: str`, `AGENT_GIT_EMAIL: str`
  - `@dataclass TreeEntry(path: str, size: int, binary: bool)`
  - `@dataclass TreeListing(sha: str, entries: list[TreeEntry], truncated: bool)`
  - `@dataclass FileContent(path: str, size: int, binary: bool, too_large: bool, text: str | None)`
  - `@dataclass FileChange(path: str, status: Literal["A","M","D","R"], added: int, removed: int, binary: bool, old_path: str | None)`
  - `@dataclass CommitInfo(sha: str, author_name: str, author_email: str, at: datetime, message: str, files: list[str], agent: bool)`
  - `list_tree(repo_slug: str, sha: str, *, max_entries: int) -> TreeListing`
  - `read_file(repo_slug: str, sha: str, path: str, *, max_bytes: int) -> FileContent | None` (None when the path is not in the tree)
  - `changes(repo_slug: str, base: str, head: str) -> list[FileChange]`
  - `commits_between(repo_slug: str, base: str | None, head: str, *, limit: int = 200) -> list[CommitInfo]`
  - `merge_base(repo_slug: str, a: str, b: str) -> str | None`, `is_ancestor(repo_slug: str, a: str, b: str) -> bool`
  - `safe_path(path: str) -> str` raising `UnsafePath(code: Literal["invalid_path","env_file_refused"])`

- [ ] **Step 1: Write the failing tests**

Seed a bare repo with `init_app_repo` under a `tmp_path` `DATA_DIR` and commits written by a local helper `_commit(slug, files: dict[str, bytes], parent: str | None, author_email: str) -> str` (plumbing: `hash-object -w`, `mktree`, `commit-tree`, `update-ref`).

```python
def test_list_tree_marks_binary_and_sizes(repo):
    sha = _commit(repo, {"a.js": b"x\n", "logo.png": b"\x89PNG\x00\x01"}, None, "p@x")
    listing = code_store.list_tree(repo, sha, max_entries=100)
    assert {(e.path, e.binary) for e in listing.entries} == {("a.js", False), ("logo.png", True)}
    assert listing.truncated is False

def test_tree_truncates_at_max_entries(repo):
    sha = _commit(repo, {f"node_modules/m{i}.js": b"x" for i in range(30)}, None, "p@x")
    listing = code_store.list_tree(repo, sha, max_entries=10)
    assert len(listing.entries) == 10 and listing.truncated is True

def test_read_file_too_large_and_binary(repo):
    sha = _commit(repo, {"big.txt": b"a" * 2000, "b.bin": b"\x00\x01"}, None, "p@x")
    assert code_store.read_file(repo, sha, "big.txt", max_bytes=1000).too_large is True
    assert code_store.read_file(repo, sha, "b.bin", max_bytes=1000).binary is True
    assert code_store.read_file(repo, sha, "missing.txt", max_bytes=1000) is None

def test_changes_counts_lines_and_marks_agent_commits(repo):
    a = _commit(repo, {"app.js": b"1\n2\n"}, None, "p@x")
    b = _commit(repo, {"app.js": b"1\n3\n", "new.js": b"n\n"}, a, code_store.AGENT_GIT_EMAIL)
    got = {c.path: (c.status, c.added, c.removed) for c in code_store.changes(repo, a, b)}
    assert got == {"app.js": ("M", 1, 1), "new.js": ("A", 1, 0)}
    assert [c.agent for c in code_store.commits_between(repo, a, b)] == [True]

@pytest.mark.parametrize("bad,code", [("../x", "invalid_path"), ("/etc/passwd", "invalid_path"), ("a/.git/config", "invalid_path"), ("a\x00b", "invalid_path"), (".env", "env_file_refused"), ("cfg/.env.local", "env_file_refused")])
def test_safe_path_refuses(bad, code):
    with pytest.raises(code_store.UnsafePath) as err:
        code_store.safe_path(bad)
    assert err.value.code == code
```

- [ ] **Step 2: Run them and see them fail**

Run: `.venv/bin/pytest tests/test_data_app_code_store.py -q`
Expected: FAIL, `ModuleNotFoundError: src.data_apps.code_store`

- [ ] **Step 3: Implement `src/data_apps/code_store.py`**

Binary detection is git's own: `git diff --numstat -z <empty-tree> <sha>` reports `-\t-` for binary files; sizes come from `git ls-tree -r -l -z <sha>`. `changes` uses `git diff --numstat -z -M base head` joined with `--name-status`. `commits_between` uses `git log -z --format=%H%x00%an%x00%ae%x00%aI%x00%B --name-only base..head` (no base: the whole history up to `limit`); `agent` is `author_email == AGENT_GIT_EMAIL`. All calls go through `storage.git(repo_path(repo_slug), ...)`.

- [ ] **Step 4: Run them and see them pass**

Run: `.venv/bin/pytest tests/test_data_app_code_store.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/data_apps/code_store.py tests/test_data_app_code_store.py
git commit -m "feat(data-apps): git read layer for the Code tab (TEAG-2358)"
```

### Task 2: Read routes, CLI and MCP

**Files:**
- Create: `app/api/data_apps_code.py`, `tests/test_data_apps_code_api.py`
- Modify: `app/main.py:1011-1018,4549-4559` (import and `include_router`), `src/audit_posture.py` (`READ_POSTURE`), `app/api/data_apps.py:196` (`_CONFIG_DEFAULTS`), `config/instance.yaml.example`, `cli/commands/data_apps.py` (docstring + `code_app`), `tests/test_cli_data_apps.py`, `app/api/mcp/foundation_tools.py` (tools + `FOUNDATION_TOOL_NAMES` :1048 + `DATA_APP_TOOL_NAMES` :1881), `cli/mcp/server.py`, `tests/test_mcp_tool_parity.py` (`STDIO_TOOL_NAMES`), `tests/test_documentation_api_triple_surface.py` (`_COHORT`), `tests/test_data_apps_surface_parity.py` (`CAPABILITIES`, `UI_SURFACE`), `.claude/skills/agnes-conventions/references/command-ux.md` (Server-only reads), `docs/api-reference.md` (section at :10121), `tests/snapshots/openapi.json`, `web/src/api/schema.d.ts`

**Interfaces:**
- Consumes: Task 1; `_get_row_or_404`, `_reject_linked`, `_effective_config` (`app/api/data_apps.py`); `can_view_data_app(user_id, row)` (`app/auth/data_app_viewer.py:111`); `data_apps_repo()`, `data_app_deployments` repo `get(id)`; `log_safe` (`src/audit_helpers.py:48`).
- Produces:
  - `resolve_code_ref(row: dict, ref: str | None) -> ResolvedRef` with `ResolvedRef(repo_slug: str, sha: str, kind: Literal["draft","live","main","deployment","sha"], label: str)`. Grammar: `None` → the row's own head (draft branch for a draft, live for an app); `live`; `main`; a draft slug of this app; `deployment:<id>`; a 40-hex sha present in the repo. Unknown → 404 `ref_not_found`.
  - `GET /api/data-apps/{slug}/code/tree?ref=&base=` → `CodeTreeOut{ref: str, sha: str, base_sha: str | None, entries: list[{path, size, binary, status: "A"|"M"|"D"|None}], truncated: bool, limits: {open_max_bytes, upload_max_file_bytes, upload_max_bytes, upload_max_files}}`. Default `base` for a draft: `merge_base(draft head, live)`.
  - `GET /api/data-apps/{slug}/code/file?path=&ref=` → `CodeFileOut{path, sha, size, binary, too_large, text}`.
  - `GET /api/data-apps/{slug}/code/changes?base=&head=` → `CodeChangesOut{base_sha, head_sha, files: list[{path, status, added, removed, binary, old_path, authors: list[str], agent: bool}], commits: list[CommitOut], undeployed_main: list[CommitOut], behind: BehindOut | None}`; without `base` the comparison is three-dot from the merge base with live, with `base` a plain two-way diff. `BehindOut{count: int, deployed_at: datetime | None, deployed_by: str | None, live_sha: str, commits: list[CommitOut]}` is set when `main` has commits the draft lacks.
  - Gate: `Depends(get_current_user)`, then `_get_row_or_404(slug, user=user)`, `_reject_linked(row)`, 409 `external_repo` for `repo_mode == "external"`, 403 `forbidden` unless `can_view_data_app(user["id"], row)`.
  - Audit: `log_safe(user_id, action="data_app.code.read", resource=f"data_app:{slug}", params={"ref", "path"?})`; `READ_POSTURE` entries `"GET /api/data-apps/{slug}/code/tree": "data_app.code.read"` and the same for `file` and `changes`.
  - CLI (server-only reads, help text says so, text output ends `source: server`): `agnes app code ls <slug> [--ref]`, `agnes app code show <slug> <path> [--ref]`, `agnes app code diff <slug> [--base] [--head]`, each with `--json`.
  - MCP read tools (foundation and stdio): `data_app_code_tree(slug, ref="")` `title="List Data App Code Files"`, `data_app_code_read(slug, path, ref="")`, `data_app_code_diff(slug, base="", head="")` `title="Compare Data App Code"`; all `read_only=True`.

- [ ] **Step 1: Write the failing API tests** (fixtures `api_env`, `client_as_user`, `_seed_app_with_commit` as in `tests/test_data_apps_api.py`)

```python
def test_tree_for_viewer_and_403_for_stranger(api_env): ...
    # owner seeds app "wac" with public/app.js; a user it is shared with gets 200 with path "public/app.js"; an unrelated user gets 403 "forbidden"

def test_changes_on_draft_compare_with_where_it_started(api_env): ...
    # draft "wac--zs" edits app.js; then main gets a second commit and live moves to it;
    # GET /api/data-apps/wac--zs/code/changes lists only app.js and behind.count == 1

@pytest.mark.parametrize("path", ["../x", "/etc/passwd", "a/.git/config", "cfg/.env"])
def test_file_refuses_unsafe_paths(api_env, path): ...
    # 400 with detail "invalid_path" or "env_file_refused"

def test_ref_deployment_resolves_to_its_sha(api_env): ...
    # deploy once, take deployments[0].id; ?ref=deployment:<id> returns that sha
```

CLI test in `tests/test_cli_data_apps.py`: `test_code_show_prints_text_and_source` patches `cli.commands.data_apps.api_get`, asserts the path `/api/data-apps/wac/code/file`, `params={"path": "public/app.js"}` and that output ends with `source: server`.

- [ ] **Step 2: Run them and see them fail**

Run: `.venv/bin/pytest tests/test_data_apps_code_api.py tests/test_cli_data_apps.py -k code -q`
Expected: FAIL (404 on the routes, missing CLI command)

- [ ] **Step 3: Implement the routes in `app/api/data_apps_code.py`** (`router = APIRouter(prefix="/api/data-apps")`, handlers are plain `def`), register it in `app/main.py`, add the config defaults and example keys.

- [ ] **Step 4: Add the CLI group** (`code_app = typer.Typer(help="Read an app's code.")`, `data_apps_app.add_typer(code_app, name="code", rich_help_panel=_SECTION_DEPLOY)`; help lines ≤ 80 chars, end with a period, no backticks or API paths), the command-ux rows, the three MCP tools in both servers and all registries, the `_COHORT` rows, and `CAPABILITIES` rows `code_tree`, `code_file`, `code_changes`. `UI_SURFACE` for the three: `"exempt: the Code tab lands in Task 3 of the TEAG-2358 plan"` (Task 3 replaces it).

- [ ] **Step 5: Regenerate the snapshot and add the api-reference bullets**

Run: `make update-openapi-snapshot`
Expected: `tests/snapshots/openapi.json` and `web/src/api/schema.d.ts` both changed.

- [ ] **Step 6: Run the task's tests and the surface guards**

Run: `.venv/bin/pytest tests/test_data_apps_code_api.py tests/test_cli_data_apps.py tests/test_mcp_tool_parity.py tests/test_documentation_api_triple_surface.py tests/test_data_apps_surface_parity.py tests/test_audit_read_posture.py tests/test_route_auth_guard.py tests/test_openapi_snapshot.py tests/test_api_docs_coverage.py tests/test_cli_help_panels.py -q && python3 scripts/verify_syncmap.py`
Expected: PASS; verify-syncmap prints only warnings, none blocking.

- [ ] **Step 7: Commit**

```bash
git add app/api/data_apps_code.py app/main.py app/api/data_apps.py config/instance.yaml.example src/audit_posture.py cli/commands/data_apps.py cli/mcp/server.py app/api/mcp/foundation_tools.py .claude/skills/agnes-conventions/references/command-ux.md docs/api-reference.md tests/ web/src/api/schema.d.ts
git commit -m "feat(data-apps): read an app's code over REST, CLI and MCP (TEAG-2358)"
```

### Task 3: Read-only Code and Changes in the web

**Files:**
- Create in `web/src/features/data-app-code/`: `api.ts`, `keys.ts`, `languageFor.ts`, `useCodeSession.ts`, `CodeView.tsx`, `CodeTree.tsx`, `FileEditor.tsx`, `ChangesView.tsx`, `CodeWorkspace.tsx`, `CodeWorkspace.test.tsx`, `languageFor.test.ts`
- Modify: `web/src/features/data-app-detail/sections.tsx:1410-1437` (Code section), `tests/test_data_apps_surface_parity.py` (`UI_SURFACE` rows for `code_tree`, `code_file`, `code_changes`)

**Interfaces:**
- Consumes: Task 2 routes via `schema.d.ts`; `unwrap` (`web/src/api/errors.ts:64`); patterns `ContentsTree`, `CodeBlock` (`compareTo`), `ActivityList`, `StatusMark` (tone `unpublished`), `Note`, `Timestamp`, `pluralize`, `Segmented`; `CodeEditor` from `@keboola/design/editors`.
- Produces:
  - `dataAppCodeApi(api: ApiClient)` → `{ tree(slug, q: {ref?: string; base?: string}), file(slug, path: string, ref?: string), changes(slug, q: {base?: string; head?: string}) }`; later tasks add `commit`, `update`, `publish`, `copyFromLive`, `createDraft`.
  - `CODE_TREE_KEY(slug, ref, base)`, `CODE_FILE_KEY(slug, ref, path)`, `CODE_CHANGES_KEY(slug, base, head)` (all start with `['data-app-code', slug]` so one invalidation refreshes a draft).
  - `languageFor(path: string): LANGUAGE_MODE` (`.js .mjs .cjs .jsx` → `text/javascript`, `.ts .tsx` → `text/typescript`, `.py` → `text/x-python`, `.json` → `application/json`, `.sql` → `text/x-sql`, `.sh` → `text/x-sh`, `.toml` → `text/x-toml`, everything else `text/plain`).
  - `useCodeSession({ api, app, slug }: { api: ApiClient; app: DataAppDetail; slug: string })` → `CodeSession { slug; editable: boolean; openPath: string; open(path): void; showDiff: boolean; setShowDiff(on): void; tree; file; changes }` (Tasks 6, 10, 14, 15 extend it).
  - `CodeWorkspace({ session, view }: { session: CodeSession; view: 'code' | 'changes' })` renders `CodeView` or `ChangesView`.
- `FileEditor` uses `<CodeEditor value={text} previousValue={showDiff ? baseText : undefined} mode={languageFor(path)} readOnly={!session.editable} ariaLabel={`Code of ${path}`} withLineNumbers withCollapseUnchanged />`. Binary files show name, size and "Binary file. It is kept as it is and can't be edited in the browser."; too-large files say so with the limit. A truncated tree shows a `Note` "Showing the first {n} files".

- [ ] **Step 1: Write the failing tests**

```ts
// languageFor.test.ts
it('maps extensions to editor modes', () => {
  expect(languageFor('public/app.js')).toBe('text/javascript')
  expect(languageFor('api/main.py')).toBe('text/x-python')
  expect(languageFor('README.md')).toBe('text/plain')
})
```

```tsx
// CodeWorkspace.test.tsx (stub fetch, QueryClientProvider, createApiClient as in ShareDialog.test.tsx)
it('opens public/app.js read-only for a viewer and lists the draft changes', async () => { ... })
  // tree → [public/app.js M], file → text; expect textbox "Code of public/app.js" with aria-readonly true;
  // switching view to changes shows "1 file changed since the draft started" and a row "public/app.js"
it('says the tree was cut when truncated', async () => { ... }) // "Showing the first 5,000 files"
```

- [ ] **Step 2: Run them and see them fail**

Run: `pnpm --dir web exec vitest run src/features/data-app-code`
Expected: FAIL (modules missing)

- [ ] **Step 3: Implement the feature** and mount `CodeWorkspace` in the app page's Code section for anyone who can view a hosted, internal app (drafts included), with `PushAccessSection` kept under it for `ctx.canManage`; `view` switches with a `Segmented` "Code / Changes" inside the section. An app with `repo_mode == "external"` shows "This app's code lives in {repository}" with a link instead; a linked app gets no Code section.

- [ ] **Step 4: Run tests, typecheck and lint**

Run: `pnpm --dir web exec vitest run src/features/data-app-code src/routes/apps && pnpm --dir web typecheck && pnpm --dir web lint && .venv/bin/pytest tests/test_data_apps_surface_parity.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add web/src/features/data-app-code web/src/features/data-app-detail/sections.tsx tests/test_data_apps_surface_parity.py
git commit -m "feat(web): read an app's code and changes on its page (TEAG-2358)"
```

- [ ] **Step 6: Milestone check** — run the app locally (`verify-agnes-app`), seed an app with a draft, open its page: tree, file, Changes, binary file and a viewer's read-only view all work. Screenshot for the PR.

## Milestone 2 — Edit and save

### Task 4: Commit writer

**Files:**
- Modify: `src/data_apps/code_store.py`, `tests/test_data_app_code_store.py`

**Interfaces:**
- Produces:
  - `@dataclass Put(path: str, data: bytes)`, `Delete(path: str)`, `Move(src: str, dst: str)`, `Restore(path: str, from_sha: str)` (restore deletes the path when it is absent at `from_sha`); `Op = Put | Delete | Move | Restore`
  - `write_commit(repo_slug: str, branch: str, *, base: str, ops: list[Op], author_name: str, author_email: str, message: str) -> str` returning the new head.
  - `StaleBase(paths: list[str])` raised when a touched path differs between `base` and the branch head; when the head moved but no touched path changed, the ops apply on top of the head.
  - `BranchMoved` raised when `update-ref refs/heads/<branch> <new> <old>` loses a race.

- [ ] **Step 1: Write the failing tests**

```python
def test_put_keeps_crlf_and_missing_final_newline(repo): ...
    # base has "a\r\nb\r\nc" (no final newline); Put with "a\r\nB\r\nc"; read back bytes are exactly that

def test_commit_leaves_untouched_binary_blobs_identical(repo): ...
    # logo.png blob sha before == after a Put to app.js

def test_commit_on_moved_head_applies_when_paths_differ(repo): ...
    # base B; someone commits README.md → H; write_commit(base=B, ops=[Put("app.js", ...)]) succeeds with parent H

def test_commit_on_moved_head_raises_stale_base_for_touched_path(repo): ...
    # someone changes app.js after B; write_commit(base=B, Put app.js) raises StaleBase(["app.js"])

def test_restore_brings_back_a_deleted_file_and_drops_an_added_one(repo): ...
```

- [ ] **Step 2: Run them and see them fail** — `.venv/bin/pytest tests/test_data_app_code_store.py -q` → FAIL (`write_commit` missing)

- [ ] **Step 3: Implement `write_commit`** with a temporary `GIT_INDEX_FILE` (`read-tree <head>`, `update-index --add --cacheinfo` / `--remove`, `write-tree`, `commit-tree -p <head>`, `update-ref <ref> <new> <head>`), the same sequence as `replace_in_head` in `src/knowledge_repository/storage.py:163`. Author and committer env are the caller's name and email.

- [ ] **Step 4: Run them and see them pass** — same command → PASS

- [ ] **Step 5: Commit** — `git commit -m "feat(data-apps): write commits to a draft without a worktree (TEAG-2358)"`

### Task 5: Commit route, upload limits, draft reload, `code put`

**Files:**
- Modify: `app/api/data_apps_code.py`, `src/audit_posture.py` (`POSTURE`), `cli/commands/data_apps.py`, `tests/test_documentation_api_triple_surface.py` (`_EXEMPT`), `tests/test_data_apps_surface_parity.py`, `tests/test_data_app_authoring_route_coverage.py` (also scan `app.api.data_apps_code.router`), `docs/api-reference.md`, snapshot files
- Create: `app/services/data_app_code.py`
- Test: `tests/test_data_apps_code_api.py`, `tests/test_cli_data_apps.py`

**Interfaces:**
- Consumes: Task 4; `require_data_app_authoring`, `_require_app_editor`, `_require_owner_can_author` (`app/api/data_apps.py`); `run_recorded_deploy` / `redeploy_current`.
- Produces:
  - `POST /api/data-apps/{slug}/code/commit` (multipart): part `manifest` = JSON `{base: str, message: str | null, ops: [{op:"put", path, part} | {op:"delete", path} | {op:"move", from, to} | {op:"restore", path, from}]}` and file parts named by `part`. `{slug}` must be a draft (409 `not_a_draft`). Limits from config: 413 `upload_too_large` with `{limit, field}` when a file, the total or the file count exceeds them. 409 `stale_base` with `{paths}`; 409 `draft_moved` on a lost race. Response `CodeCommitOut{sha, reload: "hot" | "restart"}`. Gate `Depends(require_data_app_authoring)` + `_require_app_editor` on the parent + `_require_owner_can_author`. Posture `"POST /api/data-apps/{slug}/code/commit": "data_app.code.save"`, audit params `{puts, deletes, moves, restores, sha}`. Default message: "Edited <path>" / "Added N files" / "Renamed <a> to <b>".
  - `reload_draft(draft_row: dict, *, actor_id: str) -> Literal["hot","restart"]` in `app/services/data_app_code.py`: "hot" when the draft runs in dev mode (Task 18), otherwise starts the draft redeploy the way the wake path does (`app/api/data_apps_proxy.py`) without waiting for readiness.
  - CLI `agnes app code put <draft> <local path>... [--to <folder>] [--message]` reading files and whole folders, skipping `node_modules`, `.git`, `.DS_Store` and `.env*` like the web does, one commit; `--json`.
  - MCP: exempt in `_EXEMPT` and `CAPABILITIES` with reason "agents write an app's code through git, never through a tool".

- [ ] **Step 1: Write the failing tests**

```python
def test_commit_saves_to_draft_as_the_person(api_env): ...
    # PUT app.js via manifest; GET code/changes lists app.js with authors ["<owner name>"], agent False

def test_commit_refuses_live_slug(api_env): ...  # 409 not_a_draft

@pytest.mark.parametrize("path", ["../x", "/abs", "a/.git/HEAD", ".env.production"])
def test_commit_refuses_unsafe_paths(api_env, path): ...

def test_commit_on_moved_head_conflicts_only_on_touched_paths(api_env): ...
    # two saves on the same base: README.md then app.js → both 200; app.js twice → second 409 stale_base ["app.js"]

def test_commit_over_file_limit_is_413(api_env, monkeypatch): ...
    # data_apps.code_upload_max_file_bytes = 10; a 11-byte put → 413 upload_too_large

def test_viewer_cannot_commit(api_env): ...  # 403
```

CLI: `test_code_put_skips_node_modules_and_env` with a `tmp_path` folder; asserts the manifest's put paths.

- [ ] **Step 2: Run them and see them fail** — `.venv/bin/pytest tests/test_data_apps_code_api.py tests/test_cli_data_apps.py -k "commit or put" -q` → FAIL

- [ ] **Step 3: Implement route, service and CLI**; extend the authoring coverage test to the new router; posture, docs bullet, `make update-openapi-snapshot`.

- [ ] **Step 4: Run the task's tests and guards** — Task 2's Step 6 command plus `tests/test_audit_route_posture.py tests/test_data_app_authoring_route_coverage.py` → PASS

- [ ] **Step 5: Commit** — `git commit -m "feat(data-apps): save code to a draft from the web and the CLI (TEAG-2358)"`

### Task 6: Edit, save and the first draft in the web

**Files:**
- Modify: `web/src/features/data-app-code/{api.ts,useCodeSession.ts,FileEditor.tsx,CodeView.tsx,ChangesView.tsx,CodeWorkspace.test.tsx}`
- Create: `web/src/features/data-app-code/draftBranch.ts`, `draftBranch.test.ts`

**Interfaces:**
- Consumes: Task 5 route; `POST /api/data-apps/{slug}/drafts`, `POST /api/data-apps/{draft}/deploy` (`dataAppDetailApi` has `deploy(slug, isDraft)`).
- Produces:
  - `dataAppCodeApi.commit(draftSlug, manifest: CommitManifest, parts: Record<string, Blob>): Promise<{ sha: string; reload: 'hot' | 'restart' }>` via `sessionFetch` multipart.
  - `dataAppCodeApi.createDraft(parentSlug, branch: string): Promise<{ slug: string; branch: string }>` (POST drafts, then deploy `mode: 'dev'`); on 409 `slug_exists` retries with `-2` … `-9`.
  - `draftBranchFor(email: string): string` → local part lower-cased, `[^a-z0-9-]` → `-`, trimmed to 20 chars (`"Ana.Novak@x.io"` → `"ana-novak"`).
  - `CodeSession` gains `buffers: Record<string, string>`, `dirty: boolean`, `edit(path, text)`, `save(): Promise<void>`, `discard(path)`, `revertFile(path)` (a `restore` op from the base sha), `conflict: { paths: string[] } | null`, `reloadFromServer()`, `gone: boolean`.
- Behaviour: typing marks the file unsaved (tree dot, header "Unsaved changes ⌘S"); ⌘S and Save commit; Discard drops; a 409 `stale_base` shows a `Note` "Someone changed {path} after you opened it" with Reload; on the live slug the first Save creates the caller's draft and says "Created your draft {slug}". Closing the app section or pane with unsaved edits asks first (`ConfirmAction` "Discard unsaved edits?"). Tree or file 404 → `gone`, a `Note` "This draft was published or removed" with "Show live".

- [ ] **Step 1: Write the failing tests**

```ts
it('derives a draft branch from the email', () => {
  expect(draftBranchFor('Ana.Novak@x.io')).toBe('ana-novak')
})
```
```tsx
it('saves an edit as one commit and clears the unsaved mark', async () => { ... })
  // type into "Code of public/app.js", press Meta+S; expect a POST to /code/commit whose manifest ops == [{op:'put', path:'public/app.js', part:'p0'}]
it('shows the conflict note on 409 stale_base', async () => { ... })
it('says the draft is gone when the tree answers 404', async () => { ... })
```

- [ ] **Step 2: Run them and see them fail** — `pnpm --dir web exec vitest run src/features/data-app-code` → FAIL

- [ ] **Step 3: Implement**; every mutation declares `meta.success` (`{ inPlace: true }` for saves) per `ux-mutation-feedback`. Replace the `code_commit` row of `UI_SURFACE` with `FileEditor.tsx`.

- [ ] **Step 4: Run tests and checks** — `pnpm --dir web exec vitest run src/features/data-app-code src/patterns/ux-*.test.ts && pnpm --dir web typecheck && pnpm --dir web lint` → PASS

- [ ] **Step 5: Commit** — `git commit -m "feat(web): edit and save an app's code to your draft (TEAG-2358)"`

### Task 7: Files and folders

**Files:**
- Create: `web/src/features/data-app-code/{uploads.ts,uploads.test.ts,AddToDraftDialog.tsx,TreeMenus.tsx}`
- Modify: `CodeTree.tsx`, `useCodeSession.ts`, `CodeWorkspace.test.tsx`

**Interfaces:**
- Consumes: Task 6 `commit`; `tree.limits` (Task 2) to mark rows over the limits before sending; the server's 413 stays the hard stop. `dataAppDetailApi.pushAddress(slug)` for Clone.
- Produces:
  - **Clone…** in the tree header: a popover with `git clone <address>`, `git checkout <draft branch>` and `git push`, the two credential choices (personal access token, or **Get push address** for 24 hours), and the note that a push to the draft branch shows here and in the preview.
  - `planUpload(target: string, items: { path: string; size: number }[], existing: Set<string>, limits: { file: number; total: number; count: number }): { rows: { path: string; size: number; kind: 'new' | 'replaces' }[]; skipped: { path: string; reason: 'node_modules' | 'git' | 'system' | 'env' | 'too_large' }[] }`
  - Tree **+** menu (New file, New folder, Upload files, Upload folder) and row ⋯ (Rename or move, Delete; folders also New file here, Upload here); drop on the tree or a folder row; `AddToDraftDialog` (DialogShell) lists rows and skipped items with reasons, the `.env` note "Put secrets in Variables & secrets, not in code", and **Add N files** = one `commit` with N puts. Folder reads use `DataTransferItem.webkitGetAsEntry` and `<input webkitdirectory>`.

- [ ] **Step 1: Write the failing tests**

```ts
it('skips node_modules, .git, .DS_Store and .env files and marks replacements', () => {
  const plan = planUpload('public', [
    { path: 'kit/logo.png', size: 10 }, { path: 'kit/.env', size: 5 },
    { path: 'kit/node_modules/x.js', size: 1 }, { path: 'style.css', size: 3 },
  ], new Set(['public/style.css']), { file: 100, total: 1000, count: 10 })
  expect(plan.rows.map((r) => [r.path, r.kind])).toEqual([['public/kit/logo.png', 'new'], ['public/style.css', 'replaces']])
  expect(plan.skipped.map((s) => s.reason)).toEqual(['env', 'node_modules'])
})
```
```tsx
it('adds a dropped folder as one commit', async () => { ... })
it('deletes a folder after confirming and lists it as D in Changes', async () => { ... })
```

- [ ] **Step 2–4:** run (FAIL), implement, run (PASS) with the Task 6 command.

- [ ] **Step 5: Commit** — `git commit -m "feat(web): add, upload, rename and delete files in a draft (TEAG-2358)"`

## Milestone 3 — The chat pane and the agent

### Task 8: Tabs in the chat's app pane

**Files:**
- Modify: `web/src/features/chat/AppPreviewPane.tsx`, `web/src/features/chat/ChatPage.tsx:374,1605`, `web/src/patterns/askContext.ts`, `web/src/features/chat/askContextBlock.ts`
- Create: `web/src/features/chat/AppPreviewPane.test.tsx`

**Interfaces:**
- Consumes: Tasks 3, 6, 7; `SidePanelTabs`, `SidePanelBar` (`web/src/patterns/SidePanel.tsx:14-32`); `session.state.turnInFlight` (`useChatSession`).
- Produces:
  - `AppPreviewPane({ preview, api, turnInFlight, onAsk }: { preview: AppPreview; api: ApiClient; turnInFlight: boolean; onAsk: (ctx: AskContext) => void })` with `tabs` Preview · Code · Changes (Changes has `flag` = changed-file count) and `bar` holding `StatusMark tone="unpublished"`, the live line ("Live, deployed {relative}"), and **Publish** (wired in Task 14).
  - While `turnInFlight`, the Code tab is read-only with the note "Agnes is working on the app. You can edit again when she finishes."
  - After a save answered `reload: "restart"`, the Preview tab shows "Restarting the draft" until `preview.reload` is bumped and the iframe loads; `"hot"` reloads the iframe at once.
  - Sending a chat message with unsaved edits saves them first and toasts "Saved your edits to the draft before sending".
  - `AskContextKind` gains `'code'`; `ASK_CONTEXT_NOUN.code = 'code'`; the context line regex in `askContextBlock.ts` accepts `code`; a code ask is `{ kind: 'code', label: 'public/app.js · lines 27–53', id: '<draft slug>@<sha>:public/app.js#L27-L53' }`, attached by an **Ask Agnes** button shown for a selection.

- [ ] **Step 1: Write the failing tests**

```tsx
it('shows Preview, Code and Changes tabs with the change count', async () => { ... })
it('makes the editor read-only while a turn runs', async () => { ... })
it('attaches selected lines as a code ask', async () => { ... }) // onAsk called with kind 'code' and id ending '#L2-L3'
```

- [ ] **Step 2–4:** run `pnpm --dir web exec vitest run src/features/chat/AppPreviewPane.test.tsx src/features/chat/askContext*` (FAIL), implement, run (PASS); then `pnpm --dir web typecheck && pnpm --dir web lint`.

- [ ] **Step 5: Commit** — `git commit -m "feat(web): Preview, Code and Changes tabs in the chat's app pane (TEAG-2358)"`

- [ ] **Step 6: Milestone check** — local run plus a zs-test deploy of the branch; ask the owner to click Code and Changes in a chat before Milestone 4 starts.

### Task 9: Agnes sees the person's edits

**Files:**
- Modify: `app/chat/runner.py:5647` (sandbox env), `app/api/broker.py:1176` (`data_apps_git_broker`), `app/chat/manager.py:10401-10467` (`_deliver_local_user_message`), `src/_builtin_marketplace/plugins/data-app-builder/skills/agnes-data-apps-extras/SKILL.md`
- Create: `app/chat/data_app_edit_notes.py`, `tests/test_data_app_edit_notes.py`

**Interfaces:**
- Consumes: `AGENT_GIT_NAME`, `AGENT_GIT_EMAIL`, `commits_between`, `changes` (Task 1); `coordination().kv_get/kv_set` (`app/coordination/factory.py`); `parse(body) -> PushRequest` (`src/knowledge_repository/receive.py:96`).
- Produces:
  - Sandbox env `GIT_AUTHOR_NAME`, `GIT_COMMITTER_NAME` = `AGENT_GIT_NAME` and `GIT_AUTHOR_EMAIL`, `GIT_COMMITTER_EMAIL` = `AGENT_GIT_EMAIL`.
  - `heads_key(chat_id: str) -> str` = `f"chat-app-heads:{chat_id}"`; the value is JSON `{"<repo slug>:<branch>": "<sha>"}`, TTL 7 days.
  - `record_agent_push(chat_id: str, repo_slug: str, branches: list[str]) -> None` called by the broker after a successful push (branches from the parsed ref commands).
  - `edits_since(chat_id: str) -> list[PersonEdit]` with `PersonEdit(draft: str, author: str, path: str, added: int, removed: int, head: str)` — non-agent commits after each recorded head.
  - `note_for(edits: list[PersonEdit]) -> str` → `"[Agnes note, not written by the user. Since your last turn:\n- Ana saved public/app.js (+1 −1) to draft wac--ana\n]\n\n"` (same frame as `artifact_state_notes.note_for`).
  - `mark_told(chat_id, edits)` moves the recorded heads; called only after the stdin write succeeded, as `artifact_states_told` is.
  - Skill text: pull before editing; when a push is rejected as non-fast-forward, pull, rebase and push again; `AGNES_RUN_MODE=draft` means skip or redirect outside writes.

- [ ] **Step 1: Write the failing tests** (fake coordination KV via the existing in-memory backend; a seeded repo)

```python
def test_note_lists_only_person_commits_after_the_agent_push(repo, kv): ...
def test_note_is_empty_when_nothing_changed(repo, kv): ...
def test_mark_told_moves_the_head_so_the_note_is_said_once(repo, kv): ...
```

- [ ] **Step 2–4:** `.venv/bin/pytest tests/test_data_app_edit_notes.py -q` FAIL → implement (manager prepends `note_for(...)` beside `_with_artifact_state_note`) → PASS; plus `.venv/bin/pytest tests/ -k "broker and data_app" -q`.

- [ ] **Step 5: Commit** — `git commit -m "feat(chat): Agnes is told what a person saved to the draft (TEAG-2358)"`

### Task 10: The turn's changes and Undo

**Files:**
- Create: `web/src/features/data-app-code/useTurnChanges.ts`, `TurnChangesNote.tsx`, `useTurnChanges.test.tsx`
- Modify: `AppPreviewPane.tsx`, `CodeView.tsx`, `ChangesView.tsx`

**Interfaces:**
- Consumes: `turnInFlight`; `tree()` (for `sha`), `changes(slug, {base, head})`, `commit` with `restore` ops.
- Produces: `useTurnChanges({ api, slug, turnInFlight })` → `{ last: { start: string; end: string; files: FileChangeOut[] } | null; undo(): Promise<{ restored: string[]; skipped: string[] }> }`. It reads the head when `turnInFlight` turns true and again when it turns false; Undo restores each file to `start` with one commit, skips files whose content changed after `end` and says "Kept {path}: it changed after Agnes's turn". `TurnChangesNote` shows "Agnes changed {n} files in her last turn" with **Review changes** (opens Changes with `base=start&head=end`) and **Undo**.

- [ ] **Step 1: Write the failing tests**

```tsx
it('records the heads around a turn and lists the changed files', async () => { ... })
it('undo restores the files with one commit and skips one changed later', async () => { ... })
```

- [ ] **Step 2–4:** run (FAIL), implement, run (PASS) with `pnpm --dir web exec vitest run src/features/data-app-code`.

- [ ] **Step 5: Commit** — `git commit -m "feat(web): show and undo what Agnes changed in her last turn (TEAG-2358)"`

## Milestone 4 — Update and publish

### Task 11: Merge live into a draft

**Files:**
- Modify: `src/data_apps/code_store.py`, `app/api/data_apps_code.py`, `src/audit_posture.py`, `cli/commands/data_apps.py`, parity test files, `docs/api-reference.md`, snapshot files
- Test: `tests/test_data_app_code_store.py`, `tests/test_data_apps_code_api.py`, `tests/test_cli_data_apps.py`

**Interfaces:**
- Produces:
  - `@dataclass Conflict(path: str, kind: Literal["content","binary","delete_modify"], base: str | None, mine: str | None, theirs: str | None)` (texts only for text files under `code_open_max_bytes`)
  - `merge_main(repo_slug: str, branch: str, *, base: str, main: str, resolutions: dict[str, Resolution], author_name: str, author_email: str) -> MergeResult` where `Resolution = Literal["mine","theirs"] | bytes` and `MergeResult(sha: str | None, conflicts: list[Conflict], merged: list[str])`. Uses `git merge-tree --write-tree --no-messages -z <draft head> <main>`; a clean tree, or one where every conflict has a resolution, becomes a commit with parents `(draft head, main)` and message "Updated the draft from live"; otherwise nothing is written.
  - `POST /api/data-apps/{slug}/code/update` JSON `{base, main, resolutions: {path: {take: "mine" | "live"} | {content: str}}}` → 200 `{sha, merged}`; 409 `update_conflicts` `{conflicts, merged}` when any conflict lacks a resolution; 409 `draft_moved` when the draft or `main` moved since `base` / `main`. Draft only, same gate as commit. Posture `"POST /api/data-apps/{slug}/code/update": "data_app.code.update"`; reload via `reload_draft`.
  - CLI `agnes app code update <draft> [--take mine|live <path>]...`; MCP exempt with the Task 5 reason.

- [ ] **Step 1: Write the failing tests**

```python
def test_merge_main_clean_writes_a_merge_commit(repo): ...      # parents == [draft_head, main]
def test_merge_main_same_lines_returns_conflict_and_writes_nothing(repo): ...
def test_merge_main_with_resolutions_takes_mine_and_theirs(repo): ...
def test_binary_changed_on_both_sides_is_a_conflict(repo): ...
def test_update_route_409_lists_conflicts(api_env): ...
```

- [ ] **Step 2–4:** run (FAIL), implement, run (PASS) with Task 5's test command.

- [ ] **Step 5: Commit** — `git commit -m "feat(data-apps): update a draft from live with conflict decisions (TEAG-2358)"`

### Task 12: Publish route

**Files:**
- Modify: `app/api/data_apps.py` (route beside `delete_draft` :4006), `src/audit_posture.py`, `cli/commands/data_apps.py` (`draft_app`), `app/api/mcp/foundation_tools.py`, `cli/mcp/server.py`, parity files, `docs/api-reference.md`, snapshot files, `src/_builtin_marketplace/plugins/data-app-builder/skills/agnes-data-apps-extras/references/promote-flow.md`
- Test: `tests/test_data_apps_api.py` (class `TestPublishDraft`), `tests/test_cli_data_apps.py`

**Interfaces:**
- Consumes: `is_ancestor` (Task 1); `run_recorded_deploy(..., trigger=...)`; `_teardown_draft(repo, parent_slug, draft, conn, actor_id, held_holder=None)` (:3933).
- Produces: `POST /api/data-apps/{slug}/drafts/{draft_slug}/publish` JSON `{expected_head: str}`:
  1. 400 `not_a_draft` / 404 as `delete_draft`; gate `require_data_app_authoring` + `_require_app_editor` on the parent.
  2. 409 `draft_moved` when the draft head ≠ `expected_head`; 409 `draft_behind` unless `is_ancestor(main, draft head)`.
  3. `update-ref refs/heads/main <draft head> <old main>`; prod deploy through `run_recorded_deploy(..., trigger="publish")`.
  4. On a successful deploy, `_teardown_draft`; on a failed deploy, the draft stays and the response carries the deploy error.
  5. Posture `"POST /api/data-apps/{slug}/drafts/{draft_slug}/publish": "data_app.draft_publish"`. Response `{sha, deployment_id, draft_removed: bool}`.
  - CLI `agnes app draft publish <slug> <draft>`; MCP `data_app_publish_draft(slug, draft_slug, expected_head="")` (`read_only=False`, `destructive=True`; empty `expected_head` reads the current head). `promote-flow.md` steps 2–4 become: merge `main` into the draft branch and push, then `data_app_publish_draft`.

- [ ] **Step 1: Write the failing tests**

```python
def test_publish_fast_forwards_main_deploys_and_removes_the_draft(api_env): ...
def test_publish_refuses_a_draft_behind_main(api_env): ...   # 409 draft_behind, main unchanged
def test_publish_refuses_a_moved_draft(api_env): ...          # 409 draft_moved
```

- [ ] **Step 2–4:** run (FAIL), implement, run (PASS) with `.venv/bin/pytest tests/test_data_apps_api.py -k Publish tests/test_cli_data_apps.py -k publish` plus the Task 2 guard list.

- [ ] **Step 5: Commit** — `git commit -m "feat(data-apps): publish a draft by fast-forward only (TEAG-2358)"`

### Task 13: Git route — refuse `agnes-live`, reload a pushed draft

**Files:**
- Modify: `app/api/data_apps_git.py:111-254`
- Test: `tests/test_data_apps_git.py`

**Interfaces:**
- Consumes: `parse(body)` (`src/knowledge_repository/receive.py:96`), `report_status`, `accepts_report`; `reload_draft` (Task 5); `data_apps_repo().list_drafts(parent_id)`.
- Produces: a POST `git-receive-pack` whose commands touch `refs/heads/agnes-live` is refused before the backend runs (report-status `ng refs/heads/agnes-live live moves only through a deploy`); after a successful push, each pushed `refs/heads/<b>` matching a draft's `draft_branch` calls `reload_draft` for that draft.

- [ ] **Step 1: Write the failing tests** (class `TestDataAppsGitHttp`)

```python
def test_push_to_agnes_live_is_refused(data_apps_git_env): ...   # live ref unchanged, response contains "ng refs/heads/agnes-live"
def test_push_to_a_draft_branch_reloads_that_draft(data_apps_git_env, monkeypatch): ...  # reload_draft called once with the draft row
```

- [ ] **Step 2–4:** `.venv/bin/pytest tests/test_data_apps_git.py -q` FAIL → implement → PASS.

- [ ] **Step 5: Commit** — `git commit -m "fix(data-apps): refuse pushes to agnes-live and reload a pushed draft (TEAG-2358)"`

### Task 14: Update, conflicts and publish in the web

**Files:**
- Create: `web/src/features/data-app-code/{BehindNote.tsx,ConflictPanel.tsx,PublishDialog.tsx}`
- Modify: `useCodeSession.ts`, `ChangesView.tsx`, `CodeView.tsx`, `AppPreviewPane.tsx`, `CodeWorkspace.test.tsx`

**Interfaces:**
- Consumes: Tasks 11, 12; `changes().behind`; `onAsk`/chat send from Task 8.
- Produces: `dataAppCodeApi.update(draftSlug, body: { base: string; main: string; resolutions: Record<string, { take: 'mine' | 'live' } | { content: string }> })` and `dataAppCodeApi.publish(parentSlug, draftSlug, expectedHead: string)`; `CodeSession` gains `behind`, `update(resolutions?)`, `pendingConflicts`, `resolve(path, take | content)`, `cancelUpdate()`, `publish()`. The changes query refetches on window focus and every 60 s while the pane is open, so a publish by someone else shows up. `UI_SURFACE` rows `code_update` and `draft_publish` point at `ConflictPanel.tsx` and `PublishDialog.tsx`.
  - Bar: "Draft is behind live" when `behind`; Publish disabled with "Update the draft from live first" (also: "Save or discard your unsaved edits first", "Wait until Agnes finishes", "Nothing to publish: the draft is the same as live").
  - `BehindNote`: "Live changed after this draft started. {who} published {n} commits ({relative})." with **Update draft from live**.
  - `ConflictPanel`: "Updating from live: {n} files need a decision. {m} files merge by themselves. Nothing changes in the draft until every file is decided." Per file: Your draft / Live (`CodeBlock compareTo`), **Ask Agnes to resolve** (in the chat pane, sends "Merge live into draft {slug} and resolve the conflicts in {paths}; keep both changes where you can." as a chat message; on the app page links to Discuss in Agnes), **Keep mine**, **Take live**, footer with the git commands and **Clone…**, and **Cancel update**.
  - `PublishDialog` (`ConfirmAction`): changed file count, who gets it, undeployed commits on main named; confirm calls `publish` with `expected_head`, then closes the pane's preview of the removed draft.

- [ ] **Step 1: Write the failing tests**

```tsx
it('blocks publish while the draft is behind and updates on click', async () => { ... })
it('shows conflicts and writes the merge after Keep mine', async () => { ... })
it('publishes with the expected head', async () => { ... })
```

- [ ] **Step 2–4:** run (FAIL), implement, run (PASS) with `pnpm --dir web exec vitest run src/features/data-app-code src/features/chat/AppPreviewPane.test.tsx`.

- [ ] **Step 5: Commit** — `git commit -m "feat(web): update a draft from live, resolve conflicts and publish (TEAG-2358)"`

- [ ] **Step 6: Milestone check** — two users, two drafts: one publishes, the other sees "Draft is behind live", updates through a conflict with Keep mine, publishes. Screenshots for the PR.

## Milestone 5 — Other drafts and comparing

### Task 15: Draft switcher and Compare with

**Files:**
- Create: `web/src/features/data-app-code/{DraftSwitcher.tsx,CompareSelect.tsx,compareOptions.ts,compareOptions.test.ts}`
- Modify: `useCodeSession.ts`, `ChangesView.tsx`, `FileEditor.tsx`, `AppPreviewPane.tsx`, `CodeWorkspace.test.tsx`

**Interfaces:**
- Consumes: `DataAppDetailOut.drafts` (`{id, slug, branch, state, url}`), `GET /{slug}/deployments`, Task 2 `ref`/`base`/`head`.
- Produces:
  - `CodeSession` gains `viewing: { kind: 'mine' } | { kind: 'draft'; slug: string; who: string } | { kind: 'live' } | { kind: 'main' }`, `setViewing(v)`, `compare: CompareOption`, `setCompare(key)`; `editable` is true only for `mine`.
  - `compareOptions(viewing, ctx: { drafts; deployments; behind: boolean; mainAhead: boolean }): CompareOption[]` with `CompareOption { key: string; label: string; ref: string }`; defaults: a draft → "Where the draft started"; live → the previous deployment ("Deployed {date} ({sha7})").
  - `DraftSwitcher` (`OverflowMenu`, trigger "Your draft ▾" or "{Who}'s draft · read-only"), items: Your draft (slug, unpublished count), each other draft (slug, changed files, relative time, read-only), Live (deployed relative), Main (only when it is ahead of live).
  - Read-only views: no Save, Discard, Revert, **+**, row menus or drop; note "You are looking at {who}'s draft. It is read-only; the preview and Publish stay on your draft." with **Back to your draft**. A turn starting switches back to mine.
  - Draft against draft: "{n} files differ between your draft and {Who}'s draft"; files both drafts changed since where each started get the badge "Changed in both drafts" and the note "Whoever publishes second updates their draft first and decides the lines you both changed."; no Revert outside the default comparison.

- [ ] **Step 1: Write the failing tests**

```ts
it('lists the start, other drafts and earlier deployments for my draft', () => { ... })
it('defaults live to the previous deployment', () => { ... })
```
```tsx
it('opens another draft read-only and goes back', async () => { ... })
it('marks a file changed in both drafts', async () => { ... })
```

- [ ] **Step 2–4:** run (FAIL), implement, run (PASS) with `pnpm --dir web exec vitest run src/features/data-app-code`.

- [ ] **Step 5: Commit** — `git commit -m "feat(web): look at other drafts and live, compare any two (TEAG-2358)"`

## Milestone 6 — Service and job apps

### Task 16: Copy from live

**Files:**
- Modify: `app/api/data_apps_secrets.py`, `src/audit_posture.py`, `cli/commands/data_apps.py` (`secrets_app`), parity files (`_EXEMPT` MCP reason via `_DATA_APPS_SECRETS_REASON`), `docs/api-reference.md`, snapshot files
- Create: `web/src/features/data-app-code/CopyFromLiveDialog.tsx`
- Test: `tests/test_data_apps_secrets_copy.py`, `tests/test_cli_data_apps.py`, `CodeWorkspace.test.tsx`

**Interfaces:**
- Consumes: `_load(row)` / `_store(row, values)` (`app/api/data_apps_secrets.py:54,66`), `secret_blob`, `runtime_settings.merge_env`.
- Produces: `dataAppCodeApi.copyFromLive(draftSlug, names: { variables: string[] | null; secrets: string[] | null })`; `UI_SURFACE` row `secrets_copy_from_live` → `CopyFromLiveDialog.tsx`. `POST /api/data-apps/{slug}/secrets/copy-from-live` JSON `{variables: list[str] | null, secrets: list[str] | null}` (`null` = every name the draft lacks) → `{copied_variables: list[str], copied_secrets: list[str], skipped: list[str]}`; values never in the response; 409 `not_a_draft`; gate `require_data_app_authoring` + editor of the draft and of its parent; posture `"POST /api/data-apps/{slug}/secrets/copy-from-live": "data_app.secrets_copy"` with params `{variables, secrets, parent}` (names only). CLI `agnes app secrets copy-from-live <draft> [--name …]`. Preview tab note "The live app has {v} variables and {s} secrets this draft doesn't" with **Copy from live**; dialog groups variables and secrets, all ticked, secrets show last-changed time and the warning "A draft job or page that uses these writes to the real systems they open."

- [ ] **Step 1: Write the failing tests**

```python
def test_copy_from_live_copies_missing_names_and_keeps_the_drafts(api_env): ...
def test_copy_from_live_never_returns_values(api_env): ...
def test_copy_from_live_refuses_a_live_slug(api_env): ...   # 409 not_a_draft
def test_viewer_cannot_copy(api_env): ...                    # 403
```

- [ ] **Step 2–4:** run (FAIL), implement, run (PASS); include `tests/test_data_apps_surface_parity.py::test_no_mcp_tool_sets_a_secret` in the run.

- [ ] **Step 5: Commit** — `git commit -m "feat(data-apps): copy variables and secrets from live into a draft (TEAG-2358)"`

### Task 17: Run a job once in a draft

**Files:**
- Modify: `app/api/data_apps_jobs.py:113-145`, `app/services/data_app_jobs.py` (`job_of` :750, `start_run` :138, `_require_same_identity` :211, `mint_job_credentials` :271), `src/data_apps/spec.py:298-306` (`build_container_spec`)
- Create: `web/src/features/data-app-code/DraftJobs.tsx`
- Test: `tests/db_pg/test_data_app_jobs_pg.py`, `CodeWorkspace.test.tsx`

**Interfaces:**
- Produces:
  - `build_container_spec` sets `AGNES_RUN_MODE` = `"draft"` for a draft row and `"live"` otherwise, after the user's env so it cannot be overridden; job specs inherit it.
  - For a draft row: `GET /{slug}/jobs` lists the jobs from `_read_jobs_file(parent_slug, draft_head)` with `schedule` shown as `applies_after_publish: true`; `POST /{slug}/jobs/{name}/runs` runs that job at the draft head; `mint_job_credentials` uses the parent's slug for clone URL and git token; the identity re-check uses the draft identity without `schedulable`; audit is the existing run action with `{"draft": true}`; one running run per job per draft.
  - Preview tab note for a draft whose parent runs as a service account or has jobs: "Preview reads data as {owner}, the app's owner. Live runs as {service account}." with a link to the draft's logs (`data_app_logs` route, as the app page shows them).
  - `DraftJobs` in the Preview tab: each job with **Run in draft**, a `ConfirmAction` "Run {job} in the draft? Anything it sends outside Agnes happens for real.", and the last run's status, exit code and log tail.

- [ ] **Step 1: Write the failing tests**

```python
def test_draft_job_runs_from_the_draft_head_as_the_owner(env): ...   # run row app_id == draft id, spec env AGNES_RUN_MODE == "draft", clone ref == draft head
def test_live_container_gets_agnes_run_mode_live(env): ...
def test_draft_jobs_are_never_scheduled(env): ...
```

- [ ] **Step 2–4:** `.venv/bin/pytest tests/db_pg/test_data_app_jobs_pg.py -q` FAIL → implement → PASS; web test `it('asks before a draft run and shows its result')`.

- [ ] **Step 5: Commit** — `git commit -m "feat(data-apps): run a job once in a draft (TEAG-2358)"`

### Task 18: Hot reload for drafts with dev configs

**Files:**
- Modify: `src/data_apps/spec.py` (`build_container_spec`), `app/services/data_app_code.py` (`reload_draft` returns `"hot"`), templates under `src/_builtin_marketplace/plugins/data-app-builder/skills/dataapp-development/templates/{nodejs-app,python-app,python-node-app}/keboola-config/` and `agnes-data-apps-extras/scaffolds/nodejs-dashboard/keboola-config/` (add `supervisord-dev/app.conf`), `dataapp-development/references/python-js-apps.md:269`
- Test: `tests/test_data_apps_api.py` (spec env)

**Interfaces:**
- Produces: a draft whose head has any `keboola-config/supervisord-dev/*.conf` gets `KBC_APP_MODE=dev` in its container env; `reload_draft` returns `"hot"` for it and skips the redeploy. Before relying on it, run one draft with a dev config against the runtime image and confirm that it polls the branch with the clone token it was given and that the token outlives the draft session; if it does not, `reload_draft` keeps restarting and this task ships only the templates.

- [ ] **Step 1: Write the failing test** — `test_draft_with_dev_configs_gets_kbc_app_mode_dev` and `test_draft_without_dev_configs_has_no_kbc_app_mode`.
- [ ] **Step 2–4:** run (FAIL), implement, run (PASS) with `.venv/bin/pytest tests/test_data_apps_api.py -k kbc_app_mode -q`.
- [ ] **Step 5: Commit** — `git commit -m "feat(data-apps): hot reload drafts that ship dev configs (TEAG-2358)"`

## Milestone 7 — Docs and landing

### Task 19: Docs, glossary, changelog and the local gate

**Files:**
- Modify: `app/user_docs/data-apps.md` (new section "Reading and changing an app's code" after "Managing an app from its page", the draft-vs-live table, Copy from live, Run in draft, the CLI block lines), `GLOSSARY.md` (new entries **App draft**, **Live version**, **Publish (an app draft)**, each with _Avoid_ lines that keep them apart from **Draft Artifact** and **Working copy**), `docs/CONFIGURATION.md` (the five limits), `changelog.d/teag-2358-data-app-code-tab.md`
- Test: `tests/test_changelog_integrity.py`, the user-docs guards

- [ ] **Step 1: Write the docs and the fragment** (`### Added` bullets: Code and Changes tabs; files and folders; update from live; switcher and compare; Copy from live; Run in draft. `### Fixed`: pushes to `agnes-live` are refused).
- [ ] **Step 2: Run the local gate**

Run:
```bash
python3 scripts/verify_syncmap.py
.venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q
.venv/bin/pytest tests/test_data_app_code_store.py tests/test_data_apps_code_api.py tests/test_data_apps_git.py tests/test_data_apps_secrets_copy.py tests/test_cli_data_apps.py tests/db_pg/test_data_app_jobs_pg.py tests/test_data_app_edit_notes.py tests/test_changelog_integrity.py -q
pnpm --dir web check
python3 scripts/suite_cpu_ratchet.py "$(git merge-base origin/main HEAD)" HEAD
```
Expected: all pass; verify-syncmap clean or warnings only.

- [ ] **Step 3: Commit and push**

```bash
git add app/user_docs/data-apps.md GLOSSARY.md docs/CONFIGURATION.md changelog.d/teag-2358-data-app-code-tab.md
git commit -m "docs(data-apps): Code tab user docs, glossary and changelog (TEAG-2358)"
git push
```

### Task 20: Live E2E on a test instance

- [ ] **Step 1:** Deploy the branch image to the zs-test instance (memory: pin `AGNES_TAG`).
- [ ] **Step 2:** Walk the whole flow as two users: chat builds an app; person edits and saves; Agnes builds on it and the note names the edit; Undo; second user's draft; switcher and Compare with; first user publishes; second updates through a conflict with Ask Agnes; publish; push to `agnes-live` from a laptop is refused; Copy from live; Run in draft of a job app.
- [ ] **Step 3:** Fix what the walk finds in the owning task's files, re-run that task's tests, push, and record each finding in the PR description.
