# Developing Agnes with Codex

The Claude Code kit in `.claude/` is also the Codex kit. `CLAUDE.md` holds the
conventions and Codex reads it through `AGENTS.md`; this page covers the
one-time setup and what differs.

## One-time setup

1. **Trust the main checkout.** Accept Codex's trust prompt, or add the path to
   `~/.codex/config.toml`:

   ```toml
   [projects."/path/to/agnes-the-ai-analyst"]
   trust_level = "trusted"
   ```

   Linked worktrees inherit the main checkout's trust. In an untrusted checkout
   Codex ignores the repository's `.codex/config.toml` and hooks: `CLAUDE.md`
   is cut at 32 KiB and no project hook runs. A `-c projects...` override on
   the command line does not count as trust.
2. **Approve the hooks** when Codex asks you to review them (`/hooks` in the
   CLI). Codex asks again whenever `.codex/hooks.json` changes.
3. **Keep the main checkout on a recent commit.** In a linked worktree Codex
   takes the project hooks from the main checkout's `.codex/hooks.json`, not
   the worktree's. A main checkout on a commit without that file leaves every
   worktree without hooks. The hooks then run the worktree's own scripts.
4. **Windows:** enable symlinks (Developer Mode and `git config core.symlinks
   true`) before cloning. `AGENTS.md` and `.agents/skills/` are symlinks.

## What you get

| Claude Code | Codex |
|---|---|
| `CLAUDE.md` in every session | the same file, through `AGENTS.md` and `project_doc_max_bytes` in `.codex/config.toml` |
| skills in `.claude/skills/` | the same skills, through `.agents/skills/`; `agnes-wayfinder` only as `$agnes-wayfinder` |
| the `Skill` tool (`Skill(<name>)`), `/agnes-review`, `/agnes-build`, `/prototype` | a `$skill` mention: `$<name>`, `$agnes-review`, `$agnes-build`, `$prototype` |
| agents in `.claude/agents/` | Codex subagents of the same names, from `.codex/agents/` |
| the `SessionStart` worktree link and prototype-mode reminder (`scripts/dev/prototype_mode.py hook session-start`) | the same command, from `.codex/hooks.json` |
| the `PostToolUse` quality hook | the same script, once per file an edit touched; its advisory output (a skipped check, type findings) reaches the model too |
| the `Stop` and `SubagentStop` web typecheck (`scripts/dev/web_typecheck.py stop` / `subagent-stop`): one incremental `tsc` after the turn edited web TypeScript, reported without blocking; `subagent-stop` checks only a subagent whose checkout differs from `CLAUDE_PROJECT_DIR`'s, so a reviewer in the parent's checkout leaves the parent's pending check alone | the same script, through `scripts/codex_hook.py stop` / `subagent-stop`, its report merged into the UI gate's `systemMessage`; Codex gives the hook no `CLAUDE_PROJECT_DIR`, so `subagent-stop` never checks there and the parent's `Stop` covers the shared checkout |
| the `PreToolUse` pre-push gate (`pre_pr_guards.py` before `git push`, `gh pr create`, `gh pr ready`; `CONTRIBUTING.md` → *Verification loop*) | the same script, through `scripts/codex_hook.py` on a `Bash` tool call; a failing check denies the command with the gate's report; Codex runs it only after you approve the changed `.codex/hooks.json` (step 2 above) |
| the `PostToolUse` PR hook (`pr_next_step.py --hook` after a push or `gh pr …`) | the same script, through `scripts/codex_hook.py` on a `Bash` tool call |
| the `PreToolUse` pull-request checks of `pre_pr_guards.py` before `gh pr ready`, `create` or `merge`: never on a `proto/*` branch, and in implementation mode only once the UI flow is met in the branch's own checkout | `prototype_refusal` and `ui_flow_check`, through `scripts/codex_hook.py` on a `Bash` tool call; the guards test lane is not run there |
| the UI review gate (`ui_review_gate.py`): a first UI edit refused until the catalogue and UI playbook are read, a turn that changed UI files held until `agnes-reviewer-ui` reviews them | the same script, through `scripts/codex_hook.py` on edits, shell commands, `Stop` and `SubagentStop` |
| the auth-failure hook (`scripts/dev/auth_failure_hook.py` on `PostToolUse` and `PostToolUseFailure`): a shell command whose output shows an expired or missing `gcloud`, `gh` or `agnes` login tells the agent to stop and ask the person to run the login command | the same script, through `scripts/codex_hook.py` on a `Bash` tool call (Codex's `PostToolUse` also fires after a failed command) |
| the `UserPromptSubmit` feature-switch reminder (`scripts/dev/feature_switch_prompt_hook.py`: prompts about issues or features get a reminder of the rollout policy) and prototype-mode note (`scripts/dev/prototype_mode.py hook prompt`: on `proto/*` a reminder, elsewhere the one-time prototype-or-implementation question) | both, merged into one context by `scripts/codex_hook.py user-prompt-submit` |
| path rules in `.claude/rules/` | the rule text added to the context before an edit to a matching file, plus a skill of the same name |
| `Task`, `TeamCreate`, a named agent | the Codex subagent of the same name |
| `ccd_pr` (the desktop app's CI monitor) | `gh pr checks <N>` and `gh api 'repos/{owner}/{repo}/pulls/<N>/reviews'` |
| `CLAUDE.local.md` | nothing; it is a personal Claude Code file |

## Check that it loaded

```bash
codex debug prompt-input | grep -c 'names its tracker ID'
```

`1` means Codex has all of `CLAUDE.md`; that sentence sits near its end. `0`
means the checkout is not trusted or the limit is too low. In a session,
`/skills` lists the repository skills.

## Changing the kit

Edit `.claude/` only, then regenerate and commit the result:

```bash
.venv/bin/python scripts/dev/sync_codex_kit.py
```

`tests/test_codex_kit.py` fails in CI when the generated layer is stale. The
generated files carry no header; the generator lists them in
`.codex/generated-files.txt` and never overwrites a file it did not generate: a hand-written
`.codex/agents/<name>.toml` or `.agents/skills/<name>/` with the name of a
`.claude/` agent, command or rule stops the run, and you rename one of the two. A new
hook in `.claude/settings.json` needs a matching entry in `.codex/hooks.json`.

## Known gaps

- **Shell edits are not checked.** An edit made through a shell command rather
  than the editing tool triggers no hook, in Codex as in Claude Code.
- **Implicit rule skills are unreliable.** Codex does not always pick up the
  `frontend-patterns` skill on its own; the pre-edit hook is what delivers the
  rule.
- **The UI review gate counts a shell read.** Codex reads files through shell
  commands, so `scripts/dev/ui_review_gate.py` counts the catalogue or the UI
  playbook as read once a shell command names its path (`cat`, `sed -n`).
- **The review-round limit is not refused in Codex.** Codex has no hook before
  a subagent starts, so a fourth app review in one request is not blocked
  there; the count still stops the gate from asking for another review.
- **Network in the sandbox.** Reviewers call `gh`; your Codex sandbox may need
  to approve that network access.
- **Claude Code may learn to read `.agents/skills/`.** If it does, the thin
  `agnes-review`, `agnes-build` and `frontend-patterns` skills will appear in
  Claude Code next to the commands and rule they point at; drop the generated
  skills from `.agents/skills/` then.
