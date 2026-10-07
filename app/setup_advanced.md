## VSCode

{{ brand }} is terminal-driven. You spend most of your time talking to Claude in a terminal — not in a web app. VS Code's split-terminal layout gives you one panel for the conversation, one for diffs and tool output, and an optional third for parallel work. Files open as tabs when you need them.

### Recommended layout

- Open `~/{{ workspace_dir }}`: **File → Open Folder…** → select `~/{{ workspace_dir }}`.
- Open the built-in terminal: `Cmd` + `` ` `` on macOS, `Ctrl` + `` ` `` on Windows/Linux.
- Move terminal into the editor area: right-click the terminal tab → **"Move Terminal into Editor Area"**. Now it fills the main panel.
- Split into more terminals: `Cmd` + `\` (or `Ctrl` + `\`) splits side-by-side. One for your Claude conversation, one for diffs/output, optional third for parallel work.
- Start Claude: click into terminal → type `claude` (or `yolo` if you set that alias).

### Useful shortcuts

- `Cmd` + `P` — quick-open file by name
- `Cmd` + `B` — toggle the sidebar (Explorer)
- `Cmd` + `K` `Z` — Zen Mode (fullscreen, no chrome)
- `Cmd` + `Shift` + `P` — command palette (everything VS Code can do)

## Claude app

{{ brand }}'s plugin marketplace also works from Claude Desktop and claude.ai — same plugins, same RBAC, no terminal required. Useful when you're already inside Claude for chat and want one-click access to your team's curated tools.

Two channels share the same RBAC-filtered marketplace feed:

- **Git smart-HTTP** — preferred. Register once with `/plugin marketplace add`; Claude owns the clone/fetch cycle from then on.
- **ZIP download** — fallback for environments where the git path can't reach the server (private-CA TLS, restrictive proxies). A SessionStart hook unpacks the served bundle into `./marketplace/` on each session start.

The exact registration commands (URL, hook setup) are baked into the clipboard payload at [/setup](/setup) — the payload itself carries no token; your login is saved to a local file by the install guide's token step first. That page detects your platform and chooses the right channel automatically. The setup script also installs the bundled hooks that keep the marketplace + session telemetry in sync between Claude Desktop and the central catalog.

When to prefer the terminal anyway: large refactors, anything that touches files outside of `~/{{ workspace_dir }}`, or workflows that need Claude Code's CLI-only features (auto-mode, YOLO, custom hooks). Claude Desktop and claude.ai are best for short-form chat with read-only / well-scoped tools.

## Workspace

Your `~/{{ workspace_dir }}` workspace was created by `agnes init` and the bundled {{ brand }} plugin. Here's what each folder is for.

```
~/{{ workspace_dir }}/
├── .claude/
│   ├── skills/      # Reusable workflow templates Claude follows
│   ├── rules/       # Behavioral rules injected into every message
│   ├── hooks/       # Scripts that fire on events (session start, etc.)
│   └── settings.local.json   # Permissions allowlist (your safety net)
├── docs/
│   └── plans/       # Timestamped design docs and plans
├── projects/
│   ├── work/        # Company projects
│   ├── personal/    # Personal projects
│   └── learning/    # Experiments and tutorials
├── tasks/           # Task lists, lessons learned
├── temp/            # Scratch files, downloads
├── logs/            # Action logs (auto-generated)
└── CLAUDE.md        # Master instructions Claude reads every session
```

The `CLAUDE.md` at the root is yours to customize. Add preferences, conventions, rules — Claude reads it at the start of every session. Tell Claude: *"Add a rule to CLAUDE.md that we always use metric units."*

## Projects

Every piece of work lives in a project folder. Always start Claude from the `~/{{ workspace_dir }}` root — the welcome menu and prompt-history logging both depend on it.

### Daily startup

1. Open terminal in `~/{{ workspace_dir }}`.
2. Type `claude` (or `yolo`).
3. The agnes-welcome menu shows recent projects ranked by activity. Pick a number, type a name, or describe what you want.

### Creating and switching projects

Just tell Claude in plain English:

- *"Create a new project called 'website redesign' under work"* — Claude scaffolds folders, initializes Git, drops in a CLAUDE.md.
- *"Switch to the quarterly review project"* — Claude `cd`s and loads project context.
- *"Go back to {{ brand }} root"* — returns to `~/{{ workspace_dir }}`.

### Why this matters

The agnes-welcome hook fires only when Claude starts in `~/{{ workspace_dir }}`. Prompt-history logging uses `$PWD` to route prompts to the right project's history. Launch Claude from inside a project folder and you skip both.

## Plugins

Plugins extend Claude's capabilities. Install only what you need. Browse the operator-curated set at [/marketplace](/marketplace?tab=flea) for the marketplace tied to this {{ brand }} instance.

### How to install

Inside any Claude Code session, run the slash command from the block under each table — e.g. `/plugin install superpowers@every-marketplace`. Copy it, switch to Claude Code, paste, hit Enter. If the marketplace isn't registered yet, Claude will tell you and you can add it with `/plugin marketplace add <url>` first. Or paste the catch-all prompt at the end of this section and let Claude do the registration + install in one go.

### Essential — install these first

| Plugin | What it does |
| --- | --- |
| **superpowers** | The workflow engine — brainstorming, planning, code review, parallel agents, skill creation. Most important plugin. |
| **context7** | Fetches current library/framework docs. Bypasses Claude's knowledge cutoff. |
| **github** | Read/write GitHub repos, PRs, issues. If you use GitHub for anything. |

```
/plugin install superpowers@every-marketplace
/plugin install context7@anthropic
/plugin install github@anthropic
```

### Recommended — install when useful

| Plugin | What it does |
| --- | --- |
| **playwright** | Browser automation — screenshots, form fill, web scraping, end-to-end tests. |
| **atlassian** | Read/write Jira issues + Confluence pages. |
| **code-simplifier** | Reviews + cleans up code for clarity and consistency. |

```
/plugin install playwright@anthropic
/plugin install atlassian@anthropic
/plugin install code-simplifier@every-marketplace
```

### Optional — niche use cases

| Plugin | What it does |
| --- | --- |
| **figma** | Read Figma designs, generate code from them. |
| **playground** | Create interactive HTML tools and explorers. |
| **ralph-loop** | Iterative refinement loop — runs after implementation to catch what the first pass missed. |

```
/plugin install figma@anthropic
/plugin install playground@every-marketplace
/plugin install ralph-loop@every-marketplace
```

### Don't know which marketplace? Let Claude figure it out

Paste this prompt instead — Claude detects which marketplaces are registered, registers any missing ones, and installs in the right order:

```
Install the superpowers, context7, and github plugins for me. If they're not in any of my registered marketplaces, find the canonical source on GitHub for each one (look up the marketplace.json), register the marketplace via `/plugin marketplace add <url>`, then run `/plugin install` for each. Verify with `/plugin list` and tell me which ones are now active.
```

## Second opinions

Send your work to multiple AI models for independent review. They catch blind spots, challenge assumptions, improve quality. One of the most useful workflows you can run inside {{ brand }}.

### Codex CLI (OpenAI)

Paste this into Claude Code:

```
Install OpenAI's Codex CLI for me. Walk me through it:
1. `npm install -g @openai/codex` (run via Bash tool — npm prefix is under nvm/fnm so no sudo).
2. Symlink the binary into ~/.local/bin so non-interactive subshells find it: `ln -sf "$(command -v codex)" ~/.local/bin/codex`.
3. Authentication — pick whichever I prefer:
   - ChatGPT login (easiest, Plus/Pro included): run `codex` and select "Sign in with ChatGPT".
   - API key path: have me create a key at platform.openai.com, then store it in ~/.config/agnes/openai.env via a `read -srp` helper script (no chat exposure).
4. Verify: `codex --version`.
```

### Gemini CLI (Google)

Paste this into Claude Code:

```
Install Google's Gemini CLI for me. Walk me through it:
1. `npm install -g @google/gemini-cli`. Symlink to ~/.local/bin same as Codex.
2. Get a free API key at https://aistudio.google.com/app/apikey — open the page in my browser via `open` / `xdg-open` / `Start-Process`.
3. Tell me to copy the key. Prepare a `read -srp` helper script at ~/.claude/agnes/bin/store-gemini.sh that pipes my pasted key into the OS keychain (macOS: `security add-generic-password -U -s 'agnes-gemini-key' -a "$USER" -w "$t"`; Linux: secret-tool; Windows: cmdkey). Tell me to run `bash ~/.claude/agnes/bin/store-gemini.sh` in my terminal.
4. Verify: `gemini --version` and a low-cost test prompt.
```

### How review-panel and second-opinion work together

The bundled {{ brand }} plugin ships two skills:

- **review-panel** — runs 4 internal persona reviewers (engineer, executive, skeptic, user-voice) inside a single Claude process. Catches domain-specific blind spots before external review. No extra setup.
- **second-opinion** — sends work to whichever external CLIs are installed (Claude, Codex, Gemini) in parallel, collects feedback, synthesizes agreement vs disagreement, and presents prioritized action items.

Trigger them by saying *"Get a second opinion on this plan"*. Claude runs review-panel first, then second-opinion across all available external models.

## Skills, rules, hooks

The mechanics that turn Claude from a blank slate into a workspace that follows your conventions. Most of {{ brand }}'s day-to-day power lives here.

### Skill files

Reusable workflow templates at `.claude/skills/<name>/SKILL.md`. Invoked by name or automatically.

| Skill | Fires when |
| --- | --- |
| **brainstorming** | Before any creative or design work — explores options before committing. |
| **writing-plans** | Before any multi-step task — produces a timestamped plan in `docs/plans/`. |
| **executing-plans** | Step-by-step plan execution with checkpoints. |
| **systematic-debugging** | Before any bug fix — narrows down the failure before changing anything. |
| **verification-before-completion** | Before claiming "done" — runs the actual checks. |
| **second-opinion** | After any plan or analysis — external model review (see [Second opinions](#second-opinions)). |
| **ralph-loop** | After implementation — iterative refinement to catch the first pass's misses. |

Create your own: *"Create a skill called weekly-digest that searches Gmail for important emails from the past 7 days, categorizes them by urgency, creates an HTML report, and lists action items with deadlines."* Claude writes the skill file. Then *"Run the weekly digest"* follows the recipe.

### Rule files

Files in `.claude/rules/` injected into every Claude message. Stronger than CLAUDE.md prose — Claude can't miss them. The most important is **skill-enforcement**: a decision matrix that maps task types to required skills (entry gates: brainstorming for creative work, systematic-debugging for bugs; exit gates: second-opinion after plans, verification-before-completion before "done"). Without this rule, Claude optimizes for speed and skips the skills.

### Hook scripts

Scripts in `.claude/hooks/` that fire automatically on events:

- **SessionStart** — runs `agnes pull --quiet` so data is fresh, fires the agnes-welcome project picker.
- **SessionEnd** — runs `agnes push --quiet` so session jsonl + CLAUDE.local.md flow back to the server.
- **UserPromptSubmit** — appends prompt to history, can inject reminders or enforce workflows.

## First task

Pick whichever you can run today.

### A. Create a project plan (no services needed)

Paste this into Claude Code at the `~/{{ workspace_dir }}` root:

```
Create a new project called "Q4 strategy review" under work. Then enter plan mode and draft a 6-week project plan covering: stakeholder interviews, current-state analysis, gap identification, recommendations, and stakeholder review. Save the plan to docs/plans/.
```

### B. Process your emails (requires Google Workspace connected)

Once GWS is set up (connect the plugin from your [Library](/library), then authorize it under [My connections](/me/connections)), paste:

```
Search my Gmail for unread messages from the past 7 days. Extract anything that looks like a task or decision request, categorize by urgency (urgent / important / fyi), and produce an HTML dashboard at temp/email-digest.html with a one-line summary and link back to each message. Then tell me how many minutes it should take to clear urgent.
```

### C. Get a second opinion (requires Codex or Gemini)

After Claude produces any plan or analysis (see [Second opinions](#second-opinions) for the setup):

```
Get a second opinion on this. Run the review-panel first (4 internal personas), then send the result to all available external models (Codex, Gemini). Show me where they agree (high confidence) and where they disagree (needs my judgment).
```

## YOLO

Auto-accept mode (recommended on [Home](/home)) auto-approves edits but still gates Bash. YOLO mode goes further — auto-approves everything. Faster, broader blast radius.

> [!WARNING]
> **Review `~/.claude/settings.local.json` first.** The permissions file is the actual safety net — YOLO mode + reviewed allowlist = fast AND safe. YOLO mode + missing allowlist = unbounded shell execution. Read the file before flipping the switch.

### One-shot YOLO

Run with the flag once: `claude --dangerously-skip-permissions`. Useful for trusted batch operations.

### Persistent YOLO via shell function

Drops into `~/{{ workspace_dir }}` and launches Claude in one word. Shell function (not alias) so arguments forward through.

macOS / Linux (zsh):

```
echo 'yolo() { cd ~/{{ workspace_dir }} && claude --dangerously-skip-permissions "$@"; }' >> ~/.zshrc && source ~/.zshrc
```

Windows PowerShell:

```
if (!(Test-Path $PROFILE)) { New-Item $PROFILE -Force }
Add-Content $PROFILE '', 'function yolo { Push-Location "$env:USERPROFILE\{{ workspace_dir }}"; claude --dangerously-skip-permissions @args }'
```

Now `yolo` launches Claude in YOLO mode from your workspace. The reference `~/.claude/settings.local.json` ships with safe defaults (read freely, run common dev tools, gate destructive ops). Customize as you learn what you trust.

## Tips

Cost and troubleshooting.

### Claude plan

| Plan | Price | Best for |
| --- | --- | --- |
| **Pro** | $20/mo | Trying {{ brand }} — base limits, resets every 5–8h. Will hit limits within first week of real use. |
| **Max 5×** | $100/mo | The natural home for daily {{ brand }} use. 5× Pro limits, weekly reset. |
| **Max 20×** | $200/mo | Heavy parallel work — multiple subagents, long sessions, power users. |

Subagents and long conversations burn through quota faster than quick questions. Treat it like a data plan: Pro is the trial, Max 5× is the real subscription.

### Common pitfalls

- **"`gws` not found" after npm install** — nvm/fnm puts node binaries in a path that's only on PATH inside interactive shells. Symlink to `~/.local/bin/`: `ln -sf "$(command -v gws)" ~/.local/bin/gws`.
- **Token verification fails after storing** — Atlassian's "shown ONCE" copy panel often truncates click-and-drag selections. Use the panel's Copy button. Atlassian Cloud tokens are 192+ chars; sub-100 means truncated.
- **Claude forgets things mid-session** — long conversations push earlier context out. Move durable rules into `CLAUDE.md` or `.claude/rules/`; they survive across sessions.
- **YOLO mode runs something destructive** — review your `~/.claude/settings.local.json` allowlist. The reference one ships with sensible gates; customize as you learn what you trust.

### Getting help

The fastest debugger is Claude itself. Paste your error message into the chat. Most setup issues resolve in one or two turns.
