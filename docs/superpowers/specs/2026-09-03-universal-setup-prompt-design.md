# Universal Setup Prompt — Design & Review Package

Date: 2026-09-03
Status: prototype built and verified locally; design + roadmap up for review.
Scope: how a new user connects an AI tool to an Agnes instance — the `/home`
onboarding, the install prompt, the CLI bootstrap and the connector route.

This document is the review package for the change: it records what the
install looks like today (with evidence), the reasoning behind the new model,
what the accompanying PR ships, what is deliberately left for follow-ups, and
how the expected improvement was scored. It supersedes nothing; it is the
first design note for this surface.

---

## 1. Framing — what an install has to deliver

Agnes is a governed knowledge layer between company data and the AI tools a
team already uses. For Agnes to answer well inside a user's tool, four things
must meet:

| Ingredient | Question it answers | Connector mode | Workspace mode |
|---|---|---|---|
| **Identity** | who is asking (RBAC decides what they see) | OAuth in the browser | personal access token stored for the CLI |
| **Channel** | how queries reach Agnes | MCP connection (`/api/mcp/http`) | the `agnes` CLI, called by the agent |
| **Knowledge** | how Agnes is used (catalog, metrics, skills, rules) | tool descriptions served by the server | `CLAUDE.md` + skills + plugins installed by `agnes onboard` |
| **Data** | what the answer is computed on | queries run server-side | local parquets (`agnes pull`) |

A fifth concern, **freshness**, exists only in workspace mode (SessionStart /
SessionEnd hooks); connector mode is always current.

Installation is nothing more than delivering these ingredients. A good install
UX has the machine do as much of that delivery as possible and leaves the
person one action: signing in. The two modes are two different assemblies of
the same ingredients, and both already work in the product — the problem is
routing and packaging, not capability.

At runtime Agnes stands *beside* the conversation, never in it: user ↔ tool ↔
the tool's LLM is the loop; Agnes answers tool calls (connector mode) or is
consulted only at session boundaries (workspace mode). This is by design and
has three consequences worth preserving: Agnes carries no LLM traffic, sees no
conversation content, and a workspace keeps working through a server outage.

## 2. Current state (`main`) — findings with evidence

The not-onboarded `/home` is a five-step, Claude-Code-only terminal guide:

1. Install Claude Code (`curl … install.sh | bash`, OAuth sign-in).
2. `mkdir -p ~/Desktop/Agnes && cd ~/Desktop/Agnes`.
3. Open a terminal in that folder (overlaps step 2).
4. "Copy launch command (includes your login)" — the page mints a **90-day
   PAT** (`POST /auth/tokens`) and inlines it:
   `umask 077 && … printf '%s' '<PAT>' > ~/.agnes/token && claude --permission-mode auto --allowedTools …`.
5. "Copy install script" — a **74-line / 571-word** prompt
   (`app/web/setup_instructions.py::resolve_lines`) pasted into Claude Code:
   preamble, token-file precheck with branching fallback logic, CLI install,
   `agnes onboard --server-url … --workspace .`, restart, "Tell me: … ready".

| # | Finding | Evidence |
|---|---|---|
| E1 | The long-lived PAT travels through the clipboard and the shell command line, so it lands in shell history. | `home_not_onboarded.html` `data-cmd-template` (macOS + PowerShell variants) |
| E2 | The whole prompt is the user's chat message, i.e. part of the transcript that `agnes push` later uploads. | `resolve_lines()`; SessionEnd hook |
| E3 | The prompt's first action is `test -s ~/.agnes/token`; a skipped step 4 (the norm on `/setup`, which never writes the token) sends the user back to `/home`. | `_token_precheck_lines()` |
| E4 | The page promises "auto-detects within ~30 sec" but there is no poller; state changes only on reload, and `agnes onboard` never set the `onboarded` flag. | no `setInterval`/`EventSource` in the template; `cli/commands/onboarded.py` |
| E5 | Only Claude Code has a path (restart step, `claude`, `--allowedTools`, "Tell me"). | `_restart_lines()`, `_confirm_lines()` |
| E6 | Five independent hard-coded tool lists across `/home`, `/how-it-works` (cards and tabs), `mcp_connect.html`, `setup_advanced.html`. No registry. | grep for any registry symbol returns nothing; the `/how-it-works` docstring names the drift |
| E7 | A Claude Desktop / claude.ai / ChatGPT user has a working two-step connector route on `/how-it-works#connect`, but nothing in onboarding leads there. | `/home` template |
| E8 | The streamable MCP + OAuth mount disables itself on a plain-HTTP, non-localhost origin (RFC 8414). Any "one-click connector" story depends on TLS. | `app/main.py`, "Streamable MCP connector DISABLED" block |

Two more observations shaped the design: `/` and every post-login redirect
went to the configured home route regardless of onboarding state, so a new
user could land in chat without ever seeing `/home`; and `/admin/prompts`
already lets an operator override the install prompt, which the new design
must keep honouring.

## 3. The model: one universal prompt, a machine-readable guide, a one-time code

Inspired by the `llms.txt`-style onboarding several agent-first tools use: the
person picks their agent, gets the *same* two-line prompt for every agent, and
the agent reads the long instructions itself.

```
Set up <brand> on this machine by following the install guide at <server>/llms.txt
My one-time setup code: <code>
```

Design decisions and their reasons:

1. **Instructions move from the chat to a URL.** The person copies two lines;
   the 74-line text becomes `GET /llms.txt`, a public, secret-free document.
   Supporting a new agent becomes a registry row, not a new instruction set.
2. **The prompt is user-voiced and explicit; the guide is documentation.** An
   agent treats fetched content as untrusted data, so the authority to act must
   come from the person's message. `/llms.txt` therefore *describes* the setup
   ("running `agnes onboard …` exchanges the code for a token, initializes the
   workspace, registers the marketplace") and contains no directives to the
   model ("tell the user", "run this now") — only the shell lines themselves.
3. **A one-time setup code replaces the token in the chat.** `POST
   /api/me/setup-code` mints a single-use code (15 min) for the signed-in user
   through the existing CLI auth-code store; `agnes onboard --setup-code`
   exchanges it via the existing `POST /cli/auth/exchange`. The PAT is created
   inside the CLI and never leaves `~/.config/agnes`. This removes E1 and E3
   while keeping Agnes's standing rule that a long-lived token never appears
   in a conversation. The code is dead after exchange, so its presence in the
   transcript (and in `agnes push`) is harmless.
4. **Capability-based branching instead of a business/engineer split.** The
   agent registry marks each agent `commands` (can run a shell) or `connector`
   (chat only). Chat-only agents get the connector card; everything else gets
   the prompt. This is the routing fix for E5/E7 without asking the person to
   classify themselves.
5. **Admin control is preserved.** The `/admin/prompts` install-prompt
   override is rendered into `/llms.txt` through the same sandboxed Jinja
   pipeline `/setup` uses, so an operator keeps one prompt across both
   surfaces.
6. **`agnes onboard` closes the loop.** With no credential at all it falls
   back to the browser pairing `agnes auth login` already implements, and
   after a clean run it sets the user's `onboarded` flag (source `agnes_init`),
   which the me.py contract always anticipated.

## 4. What the accompanying PR ships

| # | Change | Where | Why |
|---|---|---|---|
| Z1 | Onboarding-aware redirects: not-onboarded users land on `/home` from `/` and after Google / Microsoft / password / first-password-setup login; onboarded users keep the configured home route. One helper, six call sites. | `app/auth/_common.py::resolve_post_login_redirect`, providers, `app/web/router.py` | a new user must see the install page |
| Z2 | `GET /llms.txt` — public, secret-free, documentation-voiced guide generated from the (admin-overridable) install prompt; CLI install lines come from one shared helper. | `app/api/llms_txt.py`, `app/web/setup_instructions.py::resolve_llms_txt`, `_install_cli_commands` | E2, E5; §3.1–3.2 |
| Z3 | `POST /api/me/setup-code` — single-use 15-minute code via the existing `cli_auth_codes` store (no new schema; PG-first ratchet untouched). | `app/api/me.py`, `app/api/cli_auth.py` (optional TTL) | E1, E3; §3.3 |
| Z4 | `agnes onboard --setup-code` / `agnes init --setup-code` (+ `AGNES_SETUP_CODE`), browser-pairing fallback when no credential exists, `auth` field in the JSON report, `onboarded` flipped after a clean run. Shared `exchange_cli_auth_code()` / `browser_login()` helpers. | `cli/commands/onboard.py`, `init.py`, `auth.py` | E3, E4; §3.6 |
| Z5 | Agent registry (10 agents, capability + hint) and the picker on `/home`, selection persisted client-side. | `app/web/agent_registry.py`, `_agent_setup.jinja` | E5, E6 (seed) |
| Z6 | The two-line prompt with "Show code" / "Copy"; the code is minted lazily on first use and kept only in page memory. | `_agent_setup.jinja` | §3.2 |
| Z7 | Connector card for chat-only agents (URL + link to the per-tool steps). | `_agent_setup.jinja` | E7 |
| Z8 | "Try it out": example prompts over the caller's RBAC-filtered catalog once onboarded; waiting copy before. | `agent_registry.build_example_prompts`, `home_page()` | closes the loop |
| Z9 | The five-step guide stays under a collapsed "Manual setup". | `home_not_onboarded.html` | restricted environments, debugging |
| Z10 | Tests: mint → exchange roundtrip, single-use, expiry, secret-free `/llms.txt`, admin override, picker rendering, CLI credential precedence and fallback; route-coverage and sync-map guards; E2E from an empty directory. | `tests/test_setup_code.py`, `tests/test_llms_txt.py`, `tests/test_home_agent_picker.py`, CLI tests | |

Dev tooling in the same PR: `make local-dev-status` (container health + recent
errors without following logs) and `DEBUG=0` in the native launch config (the
debug toolbar's profiler 500s threaded endpoints).

Verified end to end on a local instance: mint → `agnes onboard --setup-code`
from an empty folder → `overall: ok`, `auth: setup_code`, workspace files
present, token in an isolated `$HOME`; a second run with the same code is
rejected with a hint to fetch a fresh prompt.

## 5. Per-tool one-click reality (checked against current docs)

| Tool | Shortest path today | User actions | Agnes work |
|---|---|---|---|
| Claude Desktop | `.mcpb` bundle — download, double-click, OAuth on first use | 2–3 | bundle endpoint |
| VS Code / GitHub Copilot | `vscode:mcp/install?{…}` deep link ("Add to VS Code"); `code --add-mcp` for scripts; enterprise allowlist | 1 click + confirm | generate the link |
| claude.ai + Cowork | org admin adds the connector once; members click Connect | 1–2 after admin | admin runbook |
| ChatGPT | no deep link; personal connector is 5–7 steps (developer mode); workspace connector published by admin → 2–3 | 5–7 / 2–3 | two guides |
| Microsoft 365 Copilot | admin adds MCP as a Copilot Studio agent tool; users open the agent | 1–2 after admin | admin runbook |
| Cursor | analogous install deep link (format to confirm) | ~1 click | generate the link |
| Codex CLI | `codex mcp add <name> --url …`; no bundle or deep link exists | 1 command | copy button; also covered by the CLI prompt |

Only Claude Desktop and VS Code offer a genuine one-click today. For the rest
the shortest path is *admin-first*: publish once, users click Connect.

## 6. Devil's advocate — amendments folded into the roadmap

- **Value before install.** Web chat is zero-install; the primary `/home` CTA
  could be "Ask now", with the install as an offer after the first answer
  (where chat is enabled).
- **Admin-first for organisations.** For Team/Enterprise plans the end-user
  install page is nearly irrelevant in connector mode; the product is an admin
  "publish to org" wizard plus a note to the team. Self-serve one-click serves
  small teams, self-hosters and the first admin.
- **Connector as the default even for engineers.** Claude Code and Codex add a
  remote MCP in one command; workspace mode is really for analysts who need
  data locally. The picker should default to connector-style paths and treat
  the full workspace as an escalation ("need data locally?").
- **HTTPS is a precondition** for every connector one-click (E8) and belongs in
  the deployment checklist and diagnostics.
- **Discovery may replace installation.** MCP registry work and a proposed
  `/.well-known/mcp/server-card.json` point at tools discovering org servers;
  the registry should be data-driven so it can emit a server card later.

## 7. Scoring (expert estimates, to be replaced by pilot data)

Eight dimensions scored as qualities, 1–5 where **higher is better** (so
"Ease" rising from 2 to 4 means fewer user actions, 7 → 3), weights in
parentheses (sum 100).

| Dimension | Today | Prototype | Planned | What moves it |
|---|---|---|---|---|
| D1 Ease / low friction (15) | 2 | 4 | 5 | P2, P6, P7 |
| D2 Speed to first answer (15) | 2 | 4 | 4 | bounded by installing the agent itself; P8 bypasses it |
| D3 Secret handling (20) | 2 | 4 | 5 | P7 (org OAuth), rotation note for E1 |
| D4 Agent coverage (10) | 1 | 4 | 5 | P5, P6 |
| D5 Robustness (15) | 2 | 3 | 4 | P4, P9 |
| D6 Business clarity (10) | 1 | 3 | 4 | P1, P7, P8 |
| D7 Maintainability (10) | 2 | 3 | 5 | P5 |
| D8 Governance (5) | 4 | 4 | 5 | P3, P7 |
| **Weighted** | **190 / 500 (38 %)** | **365 / 500 (73 %)** | **460 / 500 (92 %)** | |

Highest expected value per change (impact × confidence): the setup code (Z3),
`/llms.txt` + the two-line prompt (Z2+Z6), then two cheap follow-ups — the
token-free launch line (P2) and the pre-step for users without an agent (P1).

## 8. Roadmap (not in this PR)

| # | Follow-up | Effort | Closes |
|---|---|---|---|
| P1 | Collapsed "Don't have an AI agent yet?" pre-step above the picker: the Claude Code installer (shared partial with the legacy guide) or a no-install route that selects a connector tile | S | **done** (PR #2344) |
| P2 | ~~Token-free launch line for Claude Code~~ — closed in revision 3: no permission-changing launch line; the `agnes init` seed is narrowed instead | — | closed |
| P3 | `/admin/prompts`: "Preview as /llms.txt" renders the unsaved override through the same pipeline as `GET /llms.txt`; writing guidance (documentation voice, variables, whole-body replacement) on the card | S | **done** (PR #2344) |
| P4 | `GET /api/me/onboarding-status` + a light poll on the not-onboarded `/home`; the page switches to the installed view and opens "Try it out" when `agnes onboard` flips the flag | M | **done** (PR #2344) |
| P5 | One registry (`app/web/agent_registry.py`) renders the `/home` picker, the `/how-it-works#connect` tab strip + panels (`_connect/<id>.html`) and the `/mcp-connect` tab strip; `/setup-advanced` is a reference document, not a tool list — only its folder default was aligned | M | **done** (PR #2344) |
| P6 | `.mcpb` for Claude Desktop, "Add to VS Code" and Cursor deep links, `codex mcp add` copy button | M | one-click for the tools that support it |
| P7 | Admin-first org publication: runbooks for claude.ai / ChatGPT / M365, default path per RBAC group | M–L | enterprise onboarding |
| P8 | "Ask now" as the primary `/home` CTA where chat is enabled | S | install as a gate |
| P9 | HTTPS precondition in the deployment checklist and `agnes diagnose` | S | E8 |
| — | Folder in the prompt (`Set up <brand> in ~/Desktop/<workspace_dir> …`) so the agent can be started anywhere; `agnes onboard --workspace <path>` already supports it | S | mkdir/cd steps |
| — | `curl -fsSL <server>/setup.sh \| sh` bootstrap that prompts for the code on the tty and ends by launching the chosen agent in the workspace — the no-agent, terminal-only path | M | users with a terminal but no agent |

## 9. Measurement and pilot

Most signals already exist; they only need to be joined into a funnel.

| Metric | Signal | Target |
|---|---|---|
| Onboarding completion within 24 h | `audit_log` `user_onboarded` by source (`agnes_init` vs `self_acknowledged`) | ≥ 80 % |
| Time to first answer | `setup_code_minted` → code exchange → first manifest pull / first MCP session | median < 10 min |
| Exchange failures | `/cli/auth/exchange` 400 (expired/used) per mint | < 10 %, else lengthen TTL |
| Agent refusal | manual, per agent | 0 for Claude Code, < 1 in 5 elsewhere |
| Support load | "install doesn't work" questions per 10 onboardings | −50 % vs today |

Pilot: five business users (Claude Desktop / claude.ai) and five technical
users (Claude Code ×3, Codex, Cursor), unassisted, timed, one observer.
Re-score D1, D2, D5, D6 from the results before widening.

## 10. Risks

| # | Risk | Mitigation |
|---|---|---|
| R1 | A user without a running agent is lost before "Copy" | P1, or route to the connector card / P8 |
| R2 | Claude Code in default mode asks for approval on every shell command in the guide | P2 |
| R3 | Other agents' behaviour on a fetched guide is unmeasured | pilot one user per agent; keep the guide directive-free |
| R4 | The setup code is in the transcript for up to 15 minutes before use | keep the TTL short; consider binding the code to the first exchange's client |
| R5 | `uv tool install --force` replaces a locally installed development CLI | correct for end users; testers use an isolated `HOME` |
| R6 | An existing admin override written as directives renders verbatim into `/llms.txt` | P3 |
| R7 | Connector routes silently disappear on plain-HTTP deployments | P9 |

## 11. Security notes

- The setup code is never placed in a URL or on argv; it travels in the chat
  message and is consumed by `POST /cli/auth/exchange` from stdin/flag inside
  the CLI. The audit log records the mint (TTL only), never the code.
- `/llms.txt` is unauthenticated by design and contains no secrets; it is
  generated from the same sandboxed template pipeline as `/setup`.
- The PAT created by the exchange has the same lifetime and revocation path as
  today's (`agnes auth token revoke`). Existing users who used the old step 4
  have a PAT in shell history; a release note should recommend rotation.
- Nothing in this change widens RBAC: `/api/me/setup-code` requires the
  signed-in session; the exchanged token carries the same identity.

## 12. Revision 2 — external review of the Claude Code path (2026-09-07)

The "person already has Claude Code" path was reviewed in two rounds with an
external model (OpenAI GPT-6-Astra via the Codex CLI, high reasoning). What
changed as a result, and what was deliberately not changed:

**Adopted**

- **Default workspace folder `~/<workspace_dir>` (i.e. `~/Agnes`), named in
  the prompt.** The person no longer has to start the agent in the right
  folder; `agnes onboard --workspace <path>` creates it (still asking before
  adopting a non-empty one). Desktop was rejected as a default because it is
  commonly cloud-synced and the workspace holds company data. The folder is an
  editable field on `/home`. The collapsed legacy guide still says
  `~/Desktop/…` — aligning or retiring it is a follow-up (see P10).
- **Prompt wording** (reviewer-tightened): names the server, the folder, the
  guide URL, the authorized effects, the one boundary ("ask before adopting a
  non-empty folder") and the handoff ("show the exact command to open the
  workspace in a fresh <agent> session"); the second line carries the
  single-use code with its lifetime and scope.
- **Honest sync disclosure** above the copy button: what is downloaded, that
  non-private transcripts and `CLAUDE.local.md` are uploaded to the
  organisation's server, and that private sessions are skipped.
- **Guide restructured** into: Requirements · What setup changes on this
  computer · Workspace location · Step 1 install CLI · Step 2 authenticate and
  prepare · Step 3 open in a fresh session · Verify + first question · Resume
  an interrupted setup · Troubleshooting. TLS moved out of the happy path.
  Nothing in it addresses the model about the person; ordinary imperative
  install documentation is fine (tone is not a security control).
- **Handoff printed by `agnes onboard`**: on success, the exact shell-quoted
  `cd "<path>" && claude` (PowerShell: `cd "<path>"; claude`), the trust/approve
  note and a first question; when a required step failed, "Setup is
  incomplete: <steps>" with recovery — never the success text.
- **Safe retry**: pasting the same (consumed) code again continues on the
  stored credential *if it belongs to this server* ("The setup code was not
  accepted. Continuing with your existing sign-in to <server> as <account>.");
  a connection failure stays fatal; no credential → fatal with the hint.
- **No permission-changing launch line.** The old
  `--permission-mode auto --allowedTools …` line is not offered; the page sets
  the expectation that the agent may ask for approvals.
- "Try it out" label reads **"Workspace installed. Open it in your agent to
  finish setup"** rather than implying activation.

**Not adopted, recorded**

- *Remove marketplace registration from the first run.* Kept, because it is
  what delivers skills/plugins/MCP servers and the person asked for exactly
  that; it stays non-fatal and is excluded from the success criteria.
**Revision 3 — the permission seed (round 3, decided from verified Claude
Code documentation)**

Facts checked in the current docs: the seed goes into the *project* file
`.claude/settings.json`, so it was never global; `permissions.defaultMode:
"auto"` has no effect from project or local settings (a repository cannot
switch anyone into auto mode); on Pro, Max and Team plans auto mode is the
built-in starting mode, while Enterprise plans and API-key sessions start in
Manual; allow rules resolve immediately in every mode (they skip the
classifier) and project allow rules apply once the person trusts the folder.
The first-session install commands run before the seed exists, so the seed
cannot influence them either way.

Decision: the seed is narrowed to `["Read", "Grep", "Glob", "Bash(agnes *)"]`
— every `agnes` command runs without a prompt in any mode; other shell
commands keep the person's own mode (classifier on Pro/Max/Team, a prompt in
Manual). No blanket `python`/`duckdb`/package-installer allowances: they grant
far more than routine analysis needs, and project scope controls *where* a
rule applies, not what an approved process can touch. Sandbox auto-allow
(`sandbox.enabled` + `sandbox.autoAllowBashIfSandboxed`) was considered as a
Manual-mode convenience and left out of this change (platform limits, native
Windows unsupported).

The sentence the docs and the page should use, without over-promising:

> Agnes preserves your existing Claude Code permission mode. Installation may
> require approvals; auto mode reduces them where it is enabled. After you
> trust the prepared workspace, its permission rules allow `agnes` commands
> without further approval, unless other applicable restrictions require it.
> Other commands follow Claude Code's configured permissions and your
> organisation's policy.

**Also fixed in this revision:** `_create_cli_auth_code`'s new `ttl`
parameter is resolved at call time (a default bound at definition time
ignored a patched `_CODE_TTL`); the two new routes are registered in the
OpenAPI snapshot, the API reference inventory and the triple-surface
classification (`/api/me/setup-code` is REST-only by design).

| # | Follow-up | Effort |
|---|---|---|
| P10 | ~~Align or retire the legacy Desktop-based guide~~ — **done** (PR #2344): one default folder `~/<workspace_dir>` everywhere, guarded by `tests/test_workspace_folder_default.py` | S |
| P11 | ~~Narrow the `agnes init` permission seed~~ — done in revision 3 (see above) | — |

**Revision 4 — follow-ups landed (2026-09-08)**

P1, P3, P4, P5 and P10 shipped on the PR branch (see §8/§12 statuses). Also:
`agnes onboarded status` reads the new endpoint instead of scraping `/home`;
`agnes onboard` hands `init` the legacy bootstrap token file only when it
exists, so a setup-code sign-in no longer prints the old "Get your token"
recovery note. Connector tab ids on `/how-it-works` follow the registry
(`claude-ai`, `vscode-copilot`). Not done, by choice: P6–P9 (deep links,
admin-first org publication, "Ask now", HTTPS checklist) — none is on the
Claude Code path this revision targets.

## 13. Open questions for review

1. Should `agnes onboard` keep flipping `onboarded` itself (this PR), or should
   the flag stay purely user-driven as `cli/commands/onboarded.py` originally
   intended?
2. Is 15 minutes the right TTL for the setup code, given that a person may
   read the page, install an agent, and then paste?
3. Should the picker default to connector-style paths (devil's advocate §6) or
   to Claude Code as it does now?
4. Do we ship P1 and P2 before the pilot (recommended) or measure without them?
