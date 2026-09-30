# Codex developer kit: a generated Codex layer over the Claude Code kit

Status: design, verified against Codex CLI 0.159.0 (2026-09-29). The
"Verification log" section records what was measured and what changed in the
design because of it.
Replaces the approach of PR #2991, keeping its skill symlink, Docker exclusion
and wayfinder policy ideas.

## Problem

The repository ships a development kit for Claude Code:

- `CLAUDE.md`;
- 12 skills, 11 agent definitions and 2 slash commands;
- 1 path-scoped rule;
- 2 hooks: a `SessionStart` hook that links the main checkout's shared
  `.venv`/`.env`/`data/` into a worktree, and a `PostToolUse` quality hook.

Maintainers also develop Agnes with OpenAI Codex (the `codex/*` branches in the
history). Codex sees almost none of the kit:

| Kit part | Claude Code | Codex today |
|---|---|---|
| `CLAUDE.md` (80,397 bytes on `main`) | injected into every session | not loaded; `AGENTS.md` (1 KB) points to it and the model may or may not read it |
| `.claude/skills/*` | discovered | not discovered — Codex scans `.agents/skills/` |
| `scripts/dev/worktree-link-shared.sh` at session start | runs via `.claude/settings.json` | never runs |
| `scripts/post-edit-quality.sh` after every edit | runs via `.claude/settings.json` | never runs |
| review / build teams (`.claude/agents/`, `.claude/commands/`) | spawnable agents and `/agnes-review`, `/agnes-build` | absent |
| `.claude/rules/frontend-patterns.md` (`paths: ["web/src/**"]`) | loaded for matching files | absent |

Even if Codex were pointed at `CLAUDE.md` as its instruction file, it would be cut:
Codex reads project instructions only up to `project_doc_max_bytes`, 32 KiB by
default. Measured: a symlinked `AGENTS.md` delivered 32,770 bytes of the file.

PR #2991 fixed discovery with an `.agents/skills -> ../.claude/skills` symlink
and replaced everything else with prose ("run ruff yourself", "do the review
sequentially"). Current Codex has project-scoped equivalents for all of it:
`.codex/config.toml`, `.codex/hooks.json` and `.codex/agents/*.toml`. So the
guarantees can be configuration rather than a request the model has to
remember.

## Goals

A fresh Codex session in a trusted checkout:

- **G1** has the whole of `CLAUDE.md` in context from the first turn;
- **G2** discovers the 12 skills plus `agnes-review`, `agnes-build` and the
  frontend rule, with `agnes-wayfinder`, `agnes-review` and `agnes-build`
  invocable only explicitly;
- **G3** gets the same post-edit quality feedback as Claude after a tool edit,
  and a worktree session gets the same shared-state links;
- **G4** can run the review and build teams as named Codex subagents;
- **G5** CI fails when `.claude/` changes without the Codex layer being
  regenerated.

## Non-goals

- Analyst-side Codex support (`agnes onboard` / `agnes init` for a Codex
  workspace). That is the subject of PR #2992 and a separate decision.
- Moving the kit to a vendor-neutral source directory (approach B below).
- Mapping Claude model hints (`sonnet`, `haiku`) to Codex models. Codex agents
  inherit the session's model.
- Tightening subagent sandboxes (decision D4).
- Quality checks for edits Codex makes through the shell (decision D7).
- Porting `.claude/settings.json` `env`. Its only entry enables Claude agent
  teams; Codex multi-agent is on by default (`agents.enabled` defaults to true,
  and the `multi_agent` feature is stable and on in 0.159.0).
- Codex cloud environments, and Windows beyond documenting the symlink
  requirement.

## Approach

`.claude/` stays the single source of truth. A generator derives a thin Codex
layer from it and a CI test fails on drift.

Rejected alternatives:

- **B. Vendor-neutral source, two generated adapters.** Cleanest long-term, but
  over 270 files reference `CLAUDE.md` or `.claude/` paths and every Claude Code
  workflow on the team would move. The cost buys nothing Codex needs today.
- **C. Hand-written Codex configuration.** Fastest to start and drifts with the
  first new agent or skill — the same failure as prose, in TOML.
- **`project_doc_fallback_filenames = ["CLAUDE.md"]` without an `AGENTS.md`.**
  Avoids a symlink, but in an untrusted checkout the fallback list is ignored
  and Codex gets no instructions at all, and other tools lose `AGENTS.md`. A
  symlink degrades to the first 32 KiB instead.

## Design

### 1. Instructions: `AGENTS.md` becomes a symlink to `CLAUDE.md`

- `AGENTS.md` becomes a relative symlink to `CLAUDE.md`.
- `.codex/config.toml` (hand-written) raises the instruction limit:

  ```toml
  project_doc_max_bytes = 131072
  ```

- Nothing in today's `AGENTS.md` is lost. Its pointer becomes the symlink
  itself, its configuration-values paragraph summarizes a `CLAUDE.md` section,
  and its docs-index link is in `CLAUDE.md` already.
- **Claude Code does not read the file twice.** By default Claude Code reads
  `AGENTS.md` only when no `CLAUDE.md` exists in the working directory or above
  it (Claude Code memory docs, "When Claude Code reads AGENTS.md"). With the
  opt-in `claude-md-and-agents-md` setting it skips an `AGENTS.md` it has
  already loaded.
- Other tools that read `AGENTS.md` get the full `CLAUDE.md`, which is what
  `AGENTS.md` already told them to read.
- **Trust.** Codex applies a project's `.codex/config.toml` only when the
  project is trusted, and only through trust persisted in the user's Codex
  config. A `-c projects."<path>".trust_level=...` override does not count.
  A linked worktree inherits the main checkout's trust. An untrusted checkout
  gets the first 32 KiB of `CLAUDE.md`.
- `CLAUDE.md` gains a short section, **Codex and other agents**:
  - Claude-specific names and their Codex equivalents: the `Skill` tool is a
    `$skill` mention; `Task` / `TeamCreate` is spawning the Codex subagent of
    the same name; `/agnes-review` is `$agnes-review`; `ccd_pr` does not exist,
    use `gh pr checks` and the reviews API.
  - `CLAUDE.local.md` is a Claude-only personal file.
  - `.agents/` and `.codex/` are generated or hand-maintained as described in
    the Codex guide; edit `.claude/` and run the generator.
  - Trust the main checkout in Codex, or none of this loads.

  `CLAUDE.md` ships in the image, so the section stays vendor-neutral and names
  no customer.

### 2. Skills: `.agents/skills/` as a generated directory

`.agents/skills/` is a real, tracked directory. The generator fills it with:

- **One symlink per Claude skill:** `.agents/skills/<name>` →
  `../../.claude/skills/<name>`. Codex follows symlinked skill folders, so
  `references/` and other supporting files resolve.
- **One skill per slash command:** `.agents/skills/agnes-review/` and
  `.agents/skills/agnes-build/`, each with
  - `SKILL.md`: `name` = the command's file stem, `description` = the command's
    frontmatter `description`, and a body telling Codex to read
    `.claude/commands/<name>.md` and follow it. The body says:
    - the arguments (`$ARGUMENTS`) come from the user's message;
    - tool names map per the `CLAUDE.md` section above;
    - it may spawn the named subagents the command calls for. Codex spawns
      subagents only when the user, `AGENTS.md` or a skill asks explicitly.
  - `agents/openai.yaml` with `policy.allow_implicit_invocation: false`, because
    commands are user-invoked.
- **One skill per path rule:** `.agents/skills/frontend-patterns/SKILL.md`
  generated from `.claude/rules/frontend-patterns.md`. Its description is built
  from the rule's `paths` ("Project conventions for files matching
  `web/src/**`. Use before editing or reviewing any file under `web/src/`."), and
  its body points to the rule file. Implicit matching on that description is
  unreliable (see the verification log), so the rule is also delivered by a hook
  (section 3).

Explicit-only Claude skills: for every `.claude/skills/<x>/SKILL.md` with
`disable-model-invocation: true` (today only `agnes-wayfinder`), the generator
writes `.claude/skills/<x>/agents/openai.yaml`:

```yaml
# Generated by scripts/dev/sync_codex_kit.py. Do not edit.
policy:
  allow_implicit_invocation: false
```

The file has to live inside the Claude skill folder because Codex reaches that
folder through the symlink. Claude Code ignores the extra subfolder.

One-time fix: `.claude/skills/local-chat-ui/SKILL.md` gets `name: local-chat-ui`.
Codex lists it today under its literal name, `Local Agnes Chat UI testing`,
which cannot be mentioned as a `$skill`. From then on the test in section 5
keeps every skill's `name` equal to its folder.

The generator refuses to run when a command or rule skill name collides with a
skill folder.

### 3. Hooks: one stable `hooks.json`, one dispatcher script

**D5 — in a linked worktree, Codex reads project hooks from the main checkout.**
Measured: a worktree session ran the hooks in the main checkout's
`.codex/hooks.json` and ignored the worktree's own copy. The same session took
`config.toml`, skills and custom agents from the worktree. Two consequences:

- `.codex/hooks.json` must be stable and dispatch-only. Every command resolves
  its script from the session's git toplevel, so the logic that runs is always
  the worktree's version.
- A worktree gets no hooks until the main checkout is on a commit that contains
  `.codex/hooks.json`. The Codex guide says so.

`.codex/hooks.json` (hand-written):

```json
{
  "hooks": {
    "SessionStart": [
      {
        "matcher": "startup|resume",
        "hooks": [
          {
            "type": "command",
            "command": "\"$(git rev-parse --show-toplevel)/scripts/dev/worktree-link-shared.sh\" \"$(git rev-parse --show-toplevel)\" >/dev/null 2>&1; true"
          }
        ]
      }
    ],
    "PreToolUse": [
      {
        "matcher": "Edit|Write",
        "hooks": [
          {
            "type": "command",
            "command": "python3 \"$(git rev-parse --show-toplevel)/scripts/codex_hook.py\" pre-tool-use"
          }
        ]
      }
    ],
    "PostToolUse": [
      {
        "matcher": "Edit|Write",
        "hooks": [
          {
            "type": "command",
            "command": "python3 \"$(git rev-parse --show-toplevel)/scripts/codex_hook.py\" post-tool-use"
          }
        ]
      }
    ]
  }
}
```

The `SessionStart` entry is the Claude hook's command with
`$CLAUDE_PROJECT_DIR` replaced by the git toplevel.

In Codex, `Edit|Write` matches `apply_patch`. The hook input carries
`tool_name: "apply_patch"`, the session `cwd`, and the patch text in
`tool_input.command`, with paths relative to `cwd`:

```text
*** Begin Patch
*** Add File: src/codex_probe_tmp.py
+value = undefined_name
*** End Patch
```

`scripts/codex_hook.py` must be stdlib-only, because hooks run under whatever
`python3` is on `PATH`, not the project venv. It has two subcommands and one
shared function, `paths_from_patch(patch, cwd)`. That function collects the
targets of `*** Add File:`, `*** Update File:` and `*** Move to:` lines, skips
`*** Delete File:`, resolves relative paths against `cwd`, and keeps only files
inside the git toplevel.

- **`post-tool-use`** runs `scripts/post-edit-quality.sh` once per existing
  file, passing `{"tool_input": {"file_path": "<absolute path>"}}` on stdin,
  the contract that script already has.
  - It exits 2 with the collected output when any run exited 2. That is the
    blocking feedback channel in both clients. The output is the script's own
    lines plus what the tools printed, so the model sees the ruff violations
    and not only "ruff found unresolved issues".
  - Any other non-zero exit is passed through as a hook error.
  - Otherwise it exits 0. What passing runs printed, such as advisory mypy or
    `tsc` findings or a "toolchain missing, check skipped" hint, goes to the
    model as `hookSpecificOutput.additionalContext`. Claude Code drops that
    output on exit 0; measured in Codex, it arrives as a developer message.
  - Feedback is capped at 8,000 characters, separators and markers included.
    Failing files come first: a message that fits stays whole, longer ones
    share the rest equally and end with a truncation marker, and files left
    without a useful share are counted in a closing note. Advisory output
    gets what is left, so a long advisory never pushes out a diagnostic the
    model has to fix.

  `scripts/post-edit-quality.sh` is unchanged apart from a header line naming
  the Codex caller.
- **`pre-tool-use`** delivers path-scoped rules.
  1. For each `.claude/rules/*.md` whose `paths` globs match a file in the
     patch, it prints `hookSpecificOutput.additionalContext` with that rule's
     body.
  2. It injects each rule once per `session_id`, remembered by a marker file
     under the system temp directory.
  3. It never blocks.

  The text is the rule itself, not a pointer. Measured: the context arrives
  while the edit is already under way, and the model did not stop to open a
  referenced file first.

  `paths` is read as a one-line JSON array, as in the current rule. The test in
  section 5 rejects any other format, so a rule cannot silently stop matching.

**D7 — shell edits are not covered.** In one of four measured edit runs, Codex
wrote a file through a shell command (`python3 -c ... write_text`) instead of
`apply_patch`, so neither hook fired. Claude has the same gap for `Bash` edits.
A `Stop`-hook sweep over changed files would close it for Codex, but it needs
per-turn state to avoid re-reporting pre-existing work. It is left as a
follow-up.

Hook trust in normal use: Codex asks the user to review each non-managed hook
once and records trust against the hook definition's hash. A changed
`hooks.json` asks again, which is one more reason to keep it stable.

### 4. Agents: `.codex/agents/<name>.toml`

One generated file per `.claude/agents/<name>.md`:

```toml
# Generated by scripts/dev/sync_codex_kit.py from .claude/agents/agnes-reviewer-rules.md. Do not edit.
name = "agnes-reviewer-rules"
description = "<the agent's frontmatter description>"
developer_instructions = "Your complete instructions are in .claude/agents/agnes-reviewer-rules.md at the repository root. Read that file first and follow it as your system prompt. Claude-specific tool names in it map as described in CLAUDE.md, section \"Codex and other agents\"."
```

`name`, `description` and `developer_instructions` are the three fields Codex
requires. The instructions point to the file instead of copying it, so the agent
body has one copy. `model` and `sandbox_mode` are omitted and inherit from the
parent session.

String values are written as TOML basic strings: `json.dumps` output is valid
TOML for strings, verified by round-tripping every current description through
`tomllib`. The test parses every generated file.

**D4 — no read-only sandbox for reviewers.** Dropped from the in-chat design:

- in Claude Code a tool list is not a sandbox, because `Bash` can write;
- `agnes-e2e-tester` has no Write/Edit but must run Docker and pytest, which
  write;
- Codex's `read-only` sandbox restricts network access, and reviewers call
  `gh`. The default `workspace-write` sandbox also runs with
  `network_access: false`, so a reviewer's `gh` call needs approval either way.
  That is a property of the user's Codex setup, not of this kit.

Read-only stays an instruction, exactly as in Claude today.

### 5. Generator and guard

`scripts/dev/sync_codex_kit.py`, stdlib plus PyYAML (already a dependency; the
generator runs in the project venv, unlike the hooks):

- **Inputs:** `.claude/skills/*/SKILL.md`, `.claude/commands/*.md`,
  `.claude/rules/*.md`, `.claude/agents/*.md`, each read through its YAML
  frontmatter. All 26 current frontmatters parse with `yaml.safe_load`.
- **Outputs:**
  - `.agents/skills/<skill>` symlinks;
  - the command skills and rule skills under `.agents/skills/`;
  - `agents/openai.yaml` for explicit-only Claude skills;
  - `.codex/agents/<agent>.toml`.
- **Default mode** writes the outputs and removes outputs it generated whose
  source is gone. A generated file is recognized by its marker comment, a
  symlink by its target. In `SKILL.md` the marker is a YAML comment inside the
  frontmatter, because the file's first line must stay `---`. Codex parses a
  frontmatter with such a comment.
- **It never replaces what it did not generate.** A hand-written file or a
  foreign symlink at a path the generator would write stops the run before
  anything is written or pruned, with the path in the message. `--check`
  reports the same collision.
- **`--check`** writes nothing, lists every drifted path and exits 1.
- Output is deterministic: sorted inputs, stable formatting.

`.codex/config.toml` and `.codex/hooks.json` are hand-written: one key and
three dispatch entries do not justify generation.

`tests/test_codex_kit.py`:

1. `sync_codex_kit.py --check` reports no drift. On failure the message names
   the command to run.
2. Every `.claude/skills/*/SKILL.md` has a `name` equal to its folder and a
   non-empty `description`.
3. `AGENTS.md` is a symlink resolving to `CLAUDE.md`.
4. `CLAUDE.md`'s size is below `project_doc_max_bytes` read from
   `.codex/config.toml`. On failure the message says to raise the limit or trim
   `CLAUDE.md`.
5. Every hook event in `.claude/settings.json` is either ported to
   `.codex/hooks.json` or listed in an explicit exemption set with a reason.
   Today both events, `SessionStart` and `PostToolUse`, are ported.
6. Every `.claude/rules/*.md` has a `paths` line that parses as a JSON array of
   strings.
7. `paths_from_patch` unit cases: add, update, move, delete, relative and
   absolute paths, multiple files, and a path outside the repository.
8. `post-tool-use`: the exit-code mapping, with the child process stubbed.
9. `pre-tool-use`: a matching patch emits the rule body once per session, and a
   non-matching patch emits nothing.
10. Every generated TOML parses with `tomllib` and carries the three required
    keys.
11. All three dockerignore files exclude `.codex/` and `.agents/`.

The test lives in `tests/`, so CI's full suite runs it with no workflow change.

### 6. Packaging

- `.dockerignore`, `tests/e2e/Dockerfile.e2e.dockerignore` and
  `tests/e2e/demo/Dockerfile.demo.dockerignore` exclude `.codex/` and `.agents/`.
- The `AGENTS.md` symlink ships in the image next to `CLAUDE.md`, which root
  files already do. It was not built locally (see the verification log); CI's
  `docker-build` job on the PR is the check.
- `scripts/codex_hook.py` ships in the image like the rest of `scripts/`. It is
  vendor-neutral and carries no customer content.

### 7. Documentation

- **`docs/codex-development.md`**, about 40 lines:
  - trust the main checkout in Codex; worktrees inherit it;
  - what an untrusted checkout loses: the raised limit, so `CLAUDE.md` is cut
    at 32 KiB, and the hooks;
  - worktree sessions take hooks from the main checkout's `.codex/hooks.json`,
    so the main checkout must be on a commit that has it;
  - approve the hooks when Codex asks to review them;
  - check that it loaded;
  - regenerate after editing `.claude/`;
  - enable symlinks on Windows;
  - known gaps: shell edits, and implicit use of the frontend rule skill.

  It repeats nothing from `CLAUDE.md`.
- **`docs/README.md`:** one index line.
- **`CONTRIBUTING.md`:** one sync-map row. A change under
  `.claude/agents|skills|commands|rules` means running
  `scripts/dev/sync_codex_kit.py`, with `tests/test_codex_kit.py` as the CI
  guard.
- **`changelog.d/codex-developer-kit.md`:** `### Internal`.

### 8. Live verification of the implementation

Repeat the measurements from the verification log against the real branch:

1. **G1.** `codex debug prompt-input` in a trusted worktree shows the
   `AGENTS.md` block at the full size of `CLAUDE.md`, including the merge-queue
   rule near its end.
2. **G2.** The same output lists the 12 skills minus `agnes-wayfinder`, plus
   `frontend-patterns`, and omits `agnes-review` and `agnes-build`. A live
   `$agnes-wayfinder` and `$agnes-review` load their instructions.
3. **G3.** A live session told to write a file with an undefined name through
   its editing tool receives the ruff failure. A worktree session gets `.venv`
   linked. An edit under `web/src/` receives the frontend rule as developer
   context.
4. **G4.** `$agnes-review` on a small diff spawns in-scope reviewers with
   `agent_type` set to their names; the session log shows each child's
   `agent_role`.
5. **G5.** Changing one agent's `description` without regenerating fails
   `tests/test_codex_kit.py` with the command in the message.

Results go in the PR body.

## Verification log (Codex CLI 0.159.0, 2026-09-29)

Measured in a throwaway worktree, a standalone clone and a minimal two-checkout
repository, with `codex debug prompt-input` for what the model sees and
`codex exec` plus the session logs for behavior.

| Hypothesis | Result |
|---|---|
| A symlinked `AGENTS.md` is read | **Holds.** Codex reads the target's content. |
| `project_doc_max_bytes` in `.codex/config.toml` lifts the cap | **Holds, with persisted trust.** Trusted checkout: 80,650-byte block, full file. Untrusted or trust given only via `-c`: 32,770 bytes. |
| Worktrees need their own trust | **Wrong.** A worktree inherits the main checkout's trust. |
| Per-skill symlinks in `.agents/skills/` are discovered | **Holds.** 11 of 12 Claude skills listed, `agnes-wayfinder` hidden as intended, plus `frontend-patterns`. |
| `allow_implicit_invocation: false` hides a skill but keeps `$name` working | **Holds** for `agnes-wayfinder` and the generated `agnes-review`. The latter followed its pointer to `.claude/commands/agnes-review.md`. |
| The misnamed skill needs fixing | **Holds.** Listed as `Local Agnes Chat UI testing`. |
| Project hooks run from the checkout's own `.codex/hooks.json` | **Wrong for worktrees** (D5). Holds for a standalone checkout. |
| `apply_patch` payload shape | **Holds**, as shown in section 3. |
| Exit 2 feedback reaches the model | **Holds.** The model quoted the ruff failure. |
| The `SessionStart` port links `.venv` in a worktree | **Holds.** |
| Custom agents spawn by name and read their pointer file | **Holds**, in a standalone clone and in a worktree. |
| The generated frontend rule skill is used implicitly | **Unreliable.** Used in one of two edits under `web/src/`, hence the `PreToolUse` delivery. |
| `PreToolUse` `additionalContext` reaches the model | **Holds**, as a developer message. A pointer in it was not acted on before the edit, hence the rule body. |
| Codex edits only through `apply_patch` | **Wrong.** One of four edit runs used a shell write (D7). |
| The `AGENTS.md` symlink survives the Docker build | **Not measured.** The local Docker VM had no free disk space and was not pruned. |
| Claude Code would load `CLAUDE.md` twice | **No**, per Claude Code's documentation; not measured. |

## Risks

- **Context cost.** Every Codex session loads about 80 KB of `CLAUDE.md`, as
  every Claude session does today.
- **Silent degradation when untrusted.** An untrusted checkout gets a truncated
  `CLAUDE.md` and no hooks. Nothing inside the repository can
  detect that, because project hooks need trust too. The Codex guide says so
  first.
- **Hooks follow the main checkout** (D5). A main checkout on an old branch
  silently disables the hooks for every worktree.
- **Codex format churn.** Codex documents the custom-agent format as one that
  "may evolve", and D5 is observed behavior, not documented behavior. The
  generator, the dispatcher and the test are the places to update.
- **Windows** needs symlink support for both `AGENTS.md` and `.agents/skills/`.

## Relation to open PRs

- **#2991:** close it with a link once this change opens as a PR. Its symlink,
  Docker exclusion and wayfinder policy are carried over here.
- **#2992:** out of scope and decided separately.
