# Codex developer kit: a generated Codex layer over the Claude Code kit

Status: design, awaiting review (2026-09-29).
Replaces the approach of PR #2991, keeping its skill symlink, Docker exclusion
and wayfinder policy ideas.

## Problem

The repository ships a development kit for Claude Code: `CLAUDE.md`, 12 skills,
11 agent definitions, 2 slash commands, 1 path-scoped rule and 1 `PostToolUse`
quality hook. Maintainers also develop Agnes with OpenAI Codex (the `codex/*`
branches in the history). Codex sees almost none of the kit:

| Kit part | Claude Code | Codex today |
|---|---|---|
| `CLAUDE.md` (80,397 bytes on `main`) | injected into every session | not loaded; `AGENTS.md` (1 KB) points to it and the model may or may not read it |
| `.claude/skills/*` | discovered | not discovered — Codex scans `.agents/skills/` |
| `scripts/post-edit-quality.sh` after every edit | runs via `.claude/settings.json` | never runs |
| review / build teams (`.claude/agents/`, `.claude/commands/`) | spawnable agents and `/agnes-review`, `/agnes-build` | absent |
| `.claude/rules/frontend-patterns.md` (`paths: ["web/src/**"]`) | loaded for matching files | absent |

Even if Codex were pointed at `CLAUDE.md` as its instruction file, it would be cut:
Codex reads project instructions only up to `project_doc_max_bytes`, 32 KiB by
default.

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
- **G3** gets the same post-edit quality feedback as Claude after editing a file;
- **G4** can run the review and build teams as named Codex subagents;
- **G5** and CI fails when `.claude/` changes without the Codex layer being
  regenerated.

## Non-goals

- Analyst-side Codex support (`agnes onboard` / `agnes init` for a Codex
  workspace). That is the subject of PR #2992 and a separate decision.
- Moving the kit to a vendor-neutral source directory (approach B below).
- Mapping Claude model hints (`sonnet`, `haiku`) to Codex models. Codex agents
  inherit the session's model.
- Tightening subagent sandboxes (decision D4).
- Porting `.claude/settings.json` `env`. Its only entry enables Claude agent
  teams; Codex multi-agent is on by default (`agents.enabled` defaults to true).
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

## Design

### 1. Instructions: `AGENTS.md` becomes a symlink to `CLAUDE.md`

- `AGENTS.md` becomes a relative symlink to `CLAUDE.md`.
- `.codex/config.toml` (hand-written) raises the instruction limit:

  ```toml
  project_doc_max_bytes = 131072
  ```

  `project_doc_max_bytes` is not on Codex's list of keys ignored in a
  project-local config.
- Nothing in today's `AGENTS.md` is lost. Its pointer becomes the symlink
  itself, its configuration-values paragraph summarizes a `CLAUDE.md` section,
  and its docs-index link is in `CLAUDE.md` already.
- Other tools that read `AGENTS.md` get the full `CLAUDE.md`, which is what
  `AGENTS.md` already told them to read.
- `CLAUDE.md` gains a short section, **Codex and other agents**:
  - Claude-specific names and their Codex equivalents: the `Skill` tool is a
    `$skill` mention; `Task` / `TeamCreate` is spawning the Codex subagent of
    the same name; `/agnes-review` is `$agnes-review`; `ccd_pr` does not exist,
    use `gh pr checks` and the reviews API.
  - `CLAUDE.local.md` is a Claude-only personal file.
  - `.agents/` and `.codex/` are generated; edit `.claude/` and run the
    generator.
  - The checkout must be trusted in Codex, or none of this loads.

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
    `.claude/commands/<name>.md` and follow it, taking the arguments
    (`$ARGUMENTS`) from the user's message and mapping tool names per the
    `CLAUDE.md` section above;
  - `agents/openai.yaml` with `policy.allow_implicit_invocation: false`, because
    commands are user-invoked.
- **One skill per path rule:** `.agents/skills/frontend-patterns/SKILL.md`
  generated from `.claude/rules/frontend-patterns.md`. Its description is built
  from the rule's `paths` ("Project conventions for files matching
  `web/src/**`. Use before editing or reviewing any file under `web/src/`."), and
  its body points to the rule file. Codex has no path-scoped instructions;
  implicit skill matching on that description is the closest equivalent.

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
Its current name, `Local Agnes Chat UI testing`, cannot be mentioned as a `$skill`.
From then on the test in section 5 keeps every skill's `name` equal to its folder.

The generator refuses to run when a command or rule skill name collides with a
skill folder.

### 3. Quality hook: a Codex adapter around the existing script

`.codex/hooks.json` (hand-written):

```json
{
  "hooks": {
    "PostToolUse": [
      {
        "matcher": "Edit|Write",
        "hooks": [
          {
            "type": "command",
            "command": "python3 \"$(git rev-parse --show-toplevel)/scripts/codex_post_edit.py\""
          }
        ]
      }
    ]
  }
}
```

In Codex, `Edit|Write` matches `apply_patch`, and the hook input carries the patch
text in `tool_input.command`. The git-root path follows Codex's guidance for
repo-local hooks, since Codex may be started from a subdirectory.

`scripts/codex_post_edit.py`, stdlib only:

1. Reads the Codex `PostToolUse` JSON from stdin.
2. `paths_from_patch(patch, cwd)` collects the targets of `*** Add File:`,
   `*** Update File:` and `*** Move to:` lines, skips `*** Delete File:`, and
   resolves relative paths against the payload's `cwd`.
3. Runs `scripts/post-edit-quality.sh` once per existing file, passing
   `{"tool_input": {"file_path": "<absolute path>"}}` on stdin, the contract that
   script already has.
4. Exits 2 with the collected stderr when any run exited 2. That is the blocking
   feedback channel in both clients, so the model sees the failure. Any other
   non-zero exit is passed through as a hook error. Otherwise it exits 0.

`scripts/post-edit-quality.sh` itself is unchanged apart from a header line
naming the Codex caller.

Known gap, same as Claude today: edits made through the shell (`sed`, a
heredoc) are not tool edits and do not trigger the hook.

### 4. Agents: `.codex/agents/<name>.toml`

One generated file per `.claude/agents/<name>.md`:

```toml
# Generated by scripts/dev/sync_codex_kit.py from .claude/agents/agnes-reviewer-rules.md. Do not edit.
name = "agnes-reviewer-rules"
description = "<the agent's frontmatter description>"
developer_instructions = """
Your complete instructions are in .claude/agents/agnes-reviewer-rules.md at the
repository root. Read that file first and follow it as your system prompt.
Claude-specific tool names in it map as described in CLAUDE.md, section
"Codex and other agents"."""
```

`name`, `description` and `developer_instructions` are the three fields Codex
requires. The instructions point to the file instead of copying it, so the agent
body has one copy. `model` and `sandbox_mode` are omitted and inherit from the
parent session.

String values are written as TOML basic strings: the generator's `json.dumps`
output is valid TOML for strings. The test parses every file with `tomllib`.

**D4 — no read-only sandbox for reviewers.** The in-chat design proposed running
agents without Write/Edit in a read-only sandbox. Dropped while writing this
spec, for three reasons:

- in Claude Code a tool list is not a sandbox, because `Bash` can write;
- `agnes-e2e-tester` has no Write/Edit but must run Docker and pytest, which
  write;
- reviewers call `gh`, and whether a read-only Codex subagent can reach the
  GitHub API has not been verified.

Read-only stays an instruction, exactly as in Claude today. Revisit after the
live verification in section 8.

### 5. Generator and guard

`scripts/dev/sync_codex_kit.py`, stdlib plus PyYAML (already a dependency):

- **Inputs:** `.claude/skills/*/SKILL.md`, `.claude/commands/*.md`,
  `.claude/rules/*.md`, `.claude/agents/*.md`, each read through its YAML
  frontmatter.
- **Outputs:**
  - `.agents/skills/<skill>` symlinks;
  - the command skills and rule skills under `.agents/skills/`;
  - `agents/openai.yaml` for explicit-only Claude skills;
  - `.codex/agents/<agent>.toml`.
- **Default mode** writes the outputs and removes outputs it generated whose
  source is gone. A generated file is recognized by its marker comment, a
  symlink by its target. In `SKILL.md` the marker is a YAML comment inside the
  frontmatter, because the file's first line must stay `---`.
- **`--check`** writes nothing, lists every drifted path and exits 1.
- Output is deterministic: sorted inputs, stable formatting.

`.codex/config.toml` and `.codex/hooks.json` are hand-written: one key and one
hook do not justify generation.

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
   Today the one event is `PostToolUse`, and it is ported.
6. `paths_from_patch` unit cases: add, update, move, delete, relative and
   absolute paths, multiple files.
7. The adapter's exit-code mapping, with the child process stubbed.
8. Every generated TOML parses with `tomllib` and carries the three required
   keys.
9. All three dockerignore files exclude `.codex/` and `.agents/`.

The test lives in `tests/`, so CI's full suite runs it with no workflow change.

### 6. Packaging

- `.dockerignore`, `tests/e2e/Dockerfile.e2e.dockerignore` and
  `tests/e2e/demo/Dockerfile.demo.dockerignore` exclude `.codex/` and `.agents/`.
- The `AGENTS.md` symlink ships in the image next to `CLAUDE.md`, which root
  files already do, and resolves inside the image.
- The two new scripts are vendor-neutral and carry no customer content.

### 7. Documentation

- **`docs/codex-development.md`**, about 40 lines:
  - trust the checkout, and what an untrusted checkout loses: the
    `.codex/config.toml` limit, so `CLAUDE.md` is cut at 32 KiB, plus the hook;
  - approve the hook when Codex asks to review it;
  - check that it loaded;
  - regenerate after editing `.claude/`;
  - enable symlinks on Windows;
  - known gaps.

  It repeats nothing from `CLAUDE.md`.
- **`docs/README.md`:** one index line.
- **`CONTRIBUTING.md`:** one sync-map row. A change under `.claude/agents|skills|commands|rules`
  means running `scripts/dev/sync_codex_kit.py`, with `tests/test_codex_kit.py`
  as the CI guard.
- **`changelog.d/codex-developer-kit.md`:** `### Internal`.

### 8. Live verification

Codex CLI is not installed on the machine this spec was written on. Installing
it is a prerequisite and needs the owner's consent. Then, in a trusted checkout
of the branch, in a fresh session:

1. **G1.** Ask for a detail that only appears after byte 32,768 of `CLAUDE.md`.
   For example, the merge-queue rule in "Git commits & pull requests" appears
   near the end of the file. A correct answer without a file read shows the full
   load.
2. **G2.** `/skills` lists the 12 skills plus `agnes-review`, `agnes-build` and
   `frontend-patterns`. A prompt that matches wayfinder's description does not
   trigger it, and `$agnes-wayfinder` does.
3. **G3.** Have Codex introduce an unused import into a Python file. The hook's
   ruff output appears in the transcript and Codex fixes it.
4. **G4.** `$agnes-review` on a small diff spawns the in-scope reviewers as named
   subagents in parallel.
5. **G5.** Change one agent's `description` in `.claude/agents/` without
   regenerating. `tests/test_codex_kit.py` fails and names the command.

Results go in the PR body.

## Risks

- **Context cost.** Every Codex session loads about 80 KB of `CLAUDE.md`, as
  every Claude session does today.
- **Silent degradation when untrusted.** An untrusted checkout gets a truncated
  `CLAUDE.md` and no hook. Nothing inside the repository can detect that,
  because project hooks need trust too. The Codex guide says so first.
- **Codex format churn.** Codex documents the custom-agent format as one that
  "may evolve". The generator is the one place to update.
- **Windows** needs symlink support for both `AGENTS.md` and `.agents/skills/`.

## Relation to open PRs

- **#2991:** close it with a link once this change opens as a PR. Its symlink,
  Docker exclusion and wayfinder policy are carried over here.
- **#2992:** out of scope and decided separately.
