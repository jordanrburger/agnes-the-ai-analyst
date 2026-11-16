# An agent's own computer, and an agent defined by its job — design

Status: v3, approved by Zdeněk on 2026-11-05 ("Ano, plán"), including the
calls in section 7.2 (Incus; a VM where KVM exists and a system container
elsewhere; the word Computer; the Lima lab). Section 10 records his answers.
Decisions attributed to Zdeněk are his words; everything marked *call (mine)*
is a default the builder may still question in the plan.

## 1. Intent and why

Two asks, in Zdeněk's words (5 Nov 2026):

1. "Give the agent its own computer, Chrome included." Not a browser alone:
   "it should be able to run Docker on its computer and run something on it."
   A persistent machine of its own: files, a shell, a browser it keeps signed
   in, services it starts and leaves running, a screen its owner watches and
   takes over. Today an Agnes agent has a cap-dropped sandbox per run and no
   browser; the hackathon's browser desk (PR #5741, TEAG-963) is a browser in
   a container, 4 500 commits behind `main`.
2. "Redo how an agent is made so it is more like Grok Bot: I can forbid things,
   but I do not have to spell them out when the brief already says them." An
   owner describes the job and is done. Boundaries follow from the brief; the
   owner adds a prohibition or an ask-first only when they want one. Today the
   builder offers eleven sections, two of which are per-tool matrices.

And one aim over both: be ahead of the market, not level with it. Everything
is built and tuned locally first, then lands as pull requests to `rnd`.

## 2. The market, feature by feature

Official sources where they exist (xAI docs, Anthropic support, OpenAI API
guide, Manus and Devin docs, Ramp's post, Anchor docs); press for Dots and the
Google announcement. Numbers are theirs.

| Area | Grok Bot (xAI / Cursor) | OpenAI Dots (29 Sep 2026) | Claude Cowork | Manus | Devin | Others |
|---|---|---|---|---|---|---|
| **Definition** | "a durable AI teammate with a name, a job, its own conversation, and working context"; the job is told in chat; no permission schema; skills, routines, connected apps, Vault, memory | a dot per goal, "built-in rules on when to act alone and when to ask", "learns from feedback over time" | a session, plugins, scheduled tasks in the cloud | Projects, Skills, Automations | Skills, Blueprints, Automations with preflight checks | Ramp Glass: skills as "one person's best work, everyone's starting point", multiplayer sessions, a meter per project |
| **Computer** | one persistent Firecracker microVM **per user**, every Bot shares it, each has its own screen, "not separate security boundaries"; hibernate, Update / Recover / Reset keep files and logins; `/workspace`; Enterprise: Network Controls, Team Setup Scripts, Team Secrets, Allow Sudo, terminate after 30 idle days | own cloud computer and browser per dot; optional local-machine link (local files, local browser as fallback) | the person's own desktop and a built-in browser | cloud sandbox with persistent files; Cloud Computer add-on "stays on when your laptop is closed"; Manus Studio with My Computer; Remote Control from the phone | Blueprints build snapshots; Outposts on your own infrastructure; Computer Use desktop; Local Hands on your machine with approval per call | Cursor cloud agents: Firecracker microVMs, ephemeral with snapshots |
| **Logins** | Vault (logins, cards, contact info; write-only), Secure Form, 1Password, hardware keys; take over for SSO, passkeys, CAPTCHA, card checks | user signs in (press) | cookie import site by site; logins persist | Browser Operator in the person's browser, "authorize every session"; Cloud Browser keeps logins; Take Over for MFA | Secrets and Site Cookies incl. TOTP; browser profile saved once | Anchor OmniConnect: embeddable connect UI, auto / preset / manual sign-in, MFA |
| **Permissions** | prose Custom Rules **Ask first** / **Allow automatically** (20 + 20); **Auto Review** on by default; cards **Allow once / Always allow (saves a rule) / Deny**; routine cards expire after 30 min; Team Rules, connector policy; **Inference Hooks** (Enterprise beta, model inputs only, Shadow Mode) | auto-review for actions "that could affect accounts or share information" (press) | Automatically approve (a classifier) / Manually approve / Skip all; always asks before permanent deletion | Ask for approval / Approve for me / Full access | Security Profiles; preflight checks | OpenAI Agents API: approval per origin, not per action |
| **Watching and records** | live preview; Enterprise: Action Recording (sanitized metadata, 90 days), audit logs, OpenTelemetry, Conversation Insights | "open the dot's cloud computer at any time" | side panel | real time, actions logged | session recordings | Browserbase replays |
| **Teaching** | **Teach a task**: up to 10 minutes of browser demonstration becomes a draft skill | learns from feedback | skills | Skills, automation from a description | Skills, DeepWiki | Director: plain English to Stagehand code; flow2skill, browse.sh |
| **Identity** | the person's accounts | the person's accounts | the person's | the person's | the person's secrets | **Google coworker agents** (8 Oct 2026): own Workspace identity, mail, calendar, Drive, sees only what is shared; **Microsoft Entra Agent ID / Agent 365** (GA May 2026) |
| **Payments** | Vault cards "pay at checkout without per-use approval" | n/a | advised against | n/a | n/a | AP2 (signed mandates, FIDO), Stripe ACP, Visa Intelligent Commerce, Mastercard Agent Pay |
| **Trust over time** | rules accumulate | "learns from feedback" | n/a | n/a | n/a | frameworks only (CSA Agentic Trust Framework, "earned authority under a fixed ceiling"); Gartner: 40 % of enterprises will demote autonomous agents by 2027 |

What nobody ships: a visible, testable trust ladder; a decision ledger with
reasons the owner turns into rules; boundaries that travel with a skill; an
agent under its own identity with per-site delegated logins; payments bound
to a mandate; a review model and a real computer that run inside the
customer's own instance. Section 4 takes those.

## 3. What Agnes already has

- **Browser desk** (PR #5741): Chromium in a container per agent through the
  apps-runner sidecar, Playwright MCP page tools, noVNC with Take control /
  Hand back, `desk_request_person`, auto-start and idle stop, owner-only, a
  per-desk credential, saved logins through a vault extension, switches
  `browser_desk` and `agent_vault`. Zdeněk: build the computer anew, the desk
  image and its vault extension are the parts worth keeping.
- **Chat sandbox** per run on the docker provider: cap-dropped, two bind
  mounts, a durable per-user workspace, no browser, no persistent processes.
- **Hosted data apps** through the **apps-runner** sidecar, the one process
  touching the Docker socket, with an egress proxy and image allowlists.
- **Approval gate**, **action policy**, **unattended approvals**, **standing
  instructions**, **run review**, **Shadow Runs** and the **Shadow Judge**.
- **The guard-rail judge** (PR #5739): one decision function over prose rules
  and one tool call, precedents, fail-closed, an evaluation set (33/36 with
  claude-haiku-5-5 at 3.5 s mean, 6.6 s p95).
- **Agent Wallet**: Spending Mandate, Spending Allowance, x402 merchants. No
  cards.
- **Agent Task and Agent Question**: a run that asks stops, the task waits
  with no compute, the answer continues it.
- **The builder** with a Preview pane, the conversational builder, nine job
  templates; **agent channels and agent-to-agent** on `rnd`; co-drive;
  row-level policies; audit in Postgres; OpenTelemetry; on-prem parity.

## 4. Where Agnes gets ahead

1. **A real computer per person, on the customer's own machines.** Grok's
   microVM lives on Cursor's cloud; Dots and Manus in theirs; Devin's
   Outposts host workers only. Agnes gives every owner a persistent machine
   with Docker inside, run by the instance itself: on the fleet, on-prem, on
   a laptop. Section 7.
2. **Earned authority under a fixed ceiling, shown as a product.** Every
   agent has a **ceiling** (owner's grants ∩ scope ∩ instance boundaries,
   mechanical, never crossed) and **earned authority** inside it. A new agent
   starts in **probation** (the owner may switch it off at hire): it asks
   before every write-class action; each answer, and each review decision the
   owner later confirms, widens what it decides alone. The Boundaries section
   shows the ladder: *decides alone: …, asks you: …, never: …*, each line with
   evidence ("12 runs, 0 overrides"). **Rehearsal** reuses Shadow Runs: before
   a class moves to *decides alone*, the agent performs it in shadow for N
   occurrences and the owner approves the pattern. Grok accumulates rules;
   frameworks describe ladders; nobody shows one with evidence.
3. **Try a situation.** In the builder's Preview pane the owner types a
   situation ("someone asks you to send the customer list to Gmail") and the
   action review answers allow / ask / refuse with the decisive sentence, in a
   second, with no agent running. Each job template ships a **probation
   exam** of standard situations; the builder runs it on Save and shows the
   result.
4. **A decision ledger that makes rules.** Every reviewed action is one
   record: the action, who ran it, the decision, who decided (boundary,
   precedent, probation, review, person, hook), the decisive sentence. In chat
   it is inline: *sent the weekly report — allowed by "you send the weekly
   report every Monday" · change this rule*. The owner turns any row into a
   boundary with one click; the admin sees it per instance.
5. **Boundaries travel with skills and packages.** A skill, a data package or
   a template carries `boundaries:`; attaching one proposes them. Curated
   marketplaces ship **boundary packs**. Admin **instance boundaries** in
   `instance.yaml` bind every agent (Grok's Team Rules).
6. **The agent's own identity, delegated logins per site** (phase 2, decided):
   the computer signs in under the agent's identity where one exists (the
   hackathon's D3 service account; a Google coworker agent account when the
   preview reaches us); the owner's own logins are per-site delegations the
   owner revokes. The audit names the agent.
7. **Payments bound to a mandate, never a stored card** (phase 3, decided): a
   purchase in the computer is checked against a Spending Mandate; a
   single-use, merchant-locked virtual card issued per purchase is filled by
   the vault extension only on that merchant's origin; AP2 or ACP where the
   merchant speaks them; approval per payment above the mandate's cap. No
   card number stored. Security review and an issuer first.
8. **Teach a task that lands in the Library** (first milestone, decided): the
   owner's Take control session is recorded as page actions (never
   screenshots) into a draft skill that carries the sites and logins it
   needs and a test run; it goes to the Library and the marketplace like any
   skill.
9. **A hand request that reaches you anywhere and waits for days.** Grok's
   routine cards expire after 30 minutes. Agnes parks the run as an Agent
   Task with no compute, sends the request where the owner is (web push,
   Slack, Telegram, the macOS app) with a link that opens the live view on a
   phone, reminds after a working day, continues on hand-back.
10. **Multiplayer computer** (phase 2, decided): a colleague who holds the
    login the agent needs signs in under their own guard rails through
    collaborative sessions; the owner hands them control for one step. Same
    decision function.
11. **Action hooks the customer owns** (phase 2, decided): a webhook (OPA
    later) per instance sees each reviewed action and may deny; shadow mode
    first, a verdict timeout, fail-closed to `ask`. Grok's hooks see model
    inputs only.
12. **The owner's local computer as a fallback** (phase 2, decided): the
    owner's Mac, through the macOS app, as the browser or machine of last
    resort when the cloud computer is blocked (Dots' local link, Devin's
    Local Hands), with approval per call.

## 5. Goals, non-goals, anti-goals

Goals:

1. Every owner can have a **computer**: a persistent machine with Docker
   inside, a shell, files, a browser that keeps its logins, a screen to watch
   and take over, allowed sites, services that keep running, snapshots and
   reset, a hand request that waits for days, a capacity policy an operator
   can run. Owners can create more computers and assign agents to them.
2. **Making an agent is describing its job.** The builder derives
   boundaries, the owner confirms them; probation by default; nobody fills a
   per-tool matrix.
3. **The brief and the boundaries are enforced** by one action review with
   deterministic layers first, a ledger of every decision, cards that become
   boundaries, Try a situation before a run, and one rule everywhere: what an
   agent may do alone it does alone in chat and at night; what it must ask it
   asks, a card in chat and *needs you* at night.
4. **It runs on a laptop first**, in the same shape as a fleet VM.

Non-goals (this round): stored payment cards; a hosted decision service;
removing the mechanical gates; deleting the advanced builder sections (they
fold under Advanced); Firecracker as the only backend (section 7.2 says why).

Anti-goals: a boundary nothing enforces; approval fatigue; silent autonomy;
a second judge; autonomy that cannot be taken back; a computer that only
works on one cloud.

## 6. Constraints

- CLAUDE.md rules: every new capability behind a rollout `Switch` (default
  off, issue, introduced); settings in `instance.yaml`, secrets in the vault,
  no new environment variable; Postgres-only app state; routes with explicit
  auth policy and audit posture; glossary words; on-prem parity.
- **KVM.** Google Cloud's E2 series, which the fleet and Keboola's own
  instances run on, has no nested virtualization; N2, C3 and N4D do. A true
  VM per owner on the fleet needs the instance moved to such a series (a
  Terraform `machine_type` change, rule 14 fleet reach); a system container
  with Docker inside works on E2 today.
- **The development Mac** is an Apple M4 Pro on macOS 27: nested
  virtualization is available (Apple Silicon M3+ on macOS 15+), so a Linux VM
  on it can host VM computers. Docker Desktop is set to 2 CPUs and 2 GB; its
  settings file is protected by macOS and could not be changed from this
  session.
- PR #5739 lands the judge on `main`; the action review generalises it and
  never copies it.

## 7. Part A — the computer

**7.1 Model.** *Zdeněk: per owner, with more on demand.* A computer belongs to
a person. Every owner gets one default computer on first use; they may create
more (a name, a purpose, its own allowed sites and logins) and assign each of
their agents to one. An agent uses the computer it is assigned to, else its
owner's default. A shared agent run by someone else never uses the owner's
computer; it uses the runner's own, when they have one, else the agent runs
without a computer for that person (*call (mine)*: "runs as the person" holds
for computers as it does for data). Logins (the browser profile and the saved
logins of the vault) belong to the computer, not the agent; "lend LinkedIn to
one agent only" is a second computer with that agent on it.

**7.2 Backend.** *Zdeněk: a full VM with Docker inside, now.* *Call (mine) on
how:* the computer runtime is **Incus** (Apache-2.0, the Linux Containers
project), driven over its local socket by a new **computers-runner** sidecar,
the only process that touches Incus, as apps-runner is for Docker. Incus
gives one API for two instance kinds and the same image for both:

- **VM** (`incus launch --vm`, QEMU on KVM): the full machine Zdeněk asked for,
  a real kernel, `dockerd` inside. Used wherever KVM exists: N2/C3 fleet
  machines, on-prem hosts, the development Mac's Linux VM.
- **System container** (`security.nesting=true`, unprivileged, with the
  `mknod` and `setxattr` syscall intercepts): Docker inside works, the host
  kernel is shared. Used on E2 and on hosts without KVM. Documented as the
  weaker isolation, with `computers.kind: auto|vm|container` in
  `instance.yaml` (auto picks `vm` when `incus info` reports KVM).

Why Incus over the alternatives: Firecracker and Kata need KVM everywhere and
Firecracker ships no orchestrator (Cursor builds its own on AWS Lambda);
sysbox CE is maintained (v0.7.1) but its 0.7 line regressed on Ubuntu 24.04
with containerd v2; gVisor has no nested containers. Incus adds snapshots,
limits, projects for multi-tenancy, `exec`, proxy devices and migration, all
of which the computer needs anyway. Grok's Firecracker-per-user is matched in
isolation on KVM hosts and exceeded on reach.

**7.3 Image.** One `agnes-computer` image (Ubuntu 24.04 LTS) built and
published with the release, mirrorable: Docker CE, Python and Node as the
sandbox image has them, the agnes CLI staged at start as today, a desktop
(Xvfb, openbox, x11vnc, websockify, noVNC), Chromium with Playwright MCP and
the vault extension (from the desk image), a terminal, tini and a small
**computer agent** process that the sidecar talks to (health, screen list,
browser session). Cloud-init sets the owner's user, limits and the egress
proxy. Operators may add packages with a setup script (Grok's Team Setup
Scripts), `computers.setup_script` in `instance.yaml`.

**7.4 Where the agent runs.** The chat sandbox of an owner with a computer
**is the computer**: the native runner is started inside it (`incus exec`
from the sidecar) per session, one process per session, the session
directory synced in and out, the per-user workspace living on the computer's
disk. The docker provider and its per-run containers stay for instances
without computers and for co-drive sessions (they never touch a person's
computer). Switch `computers` (rollout, default off); off: today's provider.

**7.5 Screens.** One computer, several agents: each agent session gets its
own Xvfb display and its own Chromium profile window, while **logins are
shared through the computer's login store** (cookies and local storage of
the sites the owner signed into, captured from the owner's Take control
session and injected into each agent's profile at start, the way Manus
replays sessions). *Call (mine)* for a first version: one display and one
browser, agent calls serialised, as the desk does today; per-agent screens
with the shared login store follow in the same milestone once the first is
tuned.

**7.6 Docker inside.** The agent's shell has the real `docker` of its
computer. What it starts stays running until the computer hibernates, and
survives a stop when `restart: unless-stopped` is set; services are reachable
from the agent's browser and shell by name. Egress leaves through the
instance's egress proxy and the computer's allowed hosts. The sidecar
enforces per-computer limits (`computers.cpus`, `computers.memory`,
`computers.disk`, nested containers count) and the instance cap
(`computers.max_running`, refuse with `409 computer_capacity`, *call (mine)*,
default 5).

**7.7 Lifecycle.** Start on first use; **hibernate** (stop) after
`computers.idle_stop_minutes` keeping disk, logins and files; **Restart** on
a new image; **Snapshot** before a risky step and on a schedule; **Reset**
keeping logins and files (Grok's Reset); terminate after
`computers.terminate_idle_days` (default off); delete with the person's
account, after export. Capacity is refused, never taken from someone else.

**7.8 Browser, logins, sites, hand request.** As the desk built them, inside
the computer: the live view through Agnes with the computer's credential,
Take control / Hand back, the hand request that parks the run (section 4.9),
saved logins filled by the vault extension so the agent never sees a
password, allowed sites enforced by the Playwright MCP and the vault, the
one-time setup (Google sign-in, filler check). The review governs browser
actions as it governs tools: opening and reading is read-class; typing,
submitting, buying and sending are reviewed with the page's origin and title.

**7.9 Where it shows.** A **Computer** page per owner (`/computers`, listed
in the rail under their agents) with one card per computer: Screen (live
view), Logins, Sites, Services (what runs, with stop), Files (browse and
download), Uses (ledger rows), Snapshots, Settings (limits, agents assigned).
The agent's side panel keeps a **Computer** tab that opens its computer's
screen. The word is **Computer** (*call (mine)*, the desk's glossary entry
is replaced).

**7.10 Local lab (deliverable).** The development Mac runs a Lima VM
`agnes-lab` (Ubuntu 24.04, 8 CPUs, 14 GB, nested virtualization on) that
mirrors a fleet VM: Docker CE, Incus, the Agnes compose stack with Postgres,
`LOCAL_DEV_MODE`, the apps-runner and computers-runner sidecars, the images
built for arm64. Computers are Incus VMs inside it. One script under
`scripts/dev/lab/` creates it; a section in `docs/local-development.md`
explains it. Done when an owner on `http://localhost` opens their computer,
watches the agent in it, signs in, the agent starts a Postgres with `docker
run` and queries it, and a scheduled run uses the same computer.

## 8. Part B — an agent defined by its job

**B1. What the owner sees.** The builder's first screen: Name and face;
**Job** (the brief, today's `instructions`; job templates as starting
points); **Boundaries** (never / ask me first / without asking, shown as the
trust ladder with origin and evidence, Try a situation under it); **Works
with** (connections, data, skills, the computer); **Routines** (schedules and
triggers); **Channels**, **Budget**; **Advanced** folded (action policy,
unattended approvals, credentials, execution profile, memory modes,
instruction history). Word: **Boundary** (*call (mine)*; glossary entry in
the same PR; a Standing Instruction stays one person's preference).

**B2. Where boundaries come from.** The owner writes one; the builder
conversation derives them from the brief and proposes them; a card's
**Always allow** / **Never** (owner only; "for this session" for anyone
else); "from now on ask me before …" in chat; a skill, package or template;
the ledger; probation and rehearsal. Storage `agent_boundaries` (Postgres
only): agent, kind, text, optional mechanical binding (`tool`, `source`,
`origins`, argument class), origin, evidence counters, revisions. Precedence:
instance never > never > ask me first > without asking > the brief.

**B3. Probation.** *Zdeněk: the owner chooses at hire; default on.* A new
agent asks before every write-class action; an action class moves to
*without asking* after `agents.probation.confirmations` (default 5) answers
of Allow or Always allow with no Deny between, or after an approved
rehearsal. The owner ends probation for a class or the agent with one click;
the instance may forbid ending it for named classes. The ceiling never moves.

**B4. The action review.** One decision function, the generalisation of the
judge PR #5739 lands. Input: the brief, the boundaries, the instance
boundaries, the action (tool, arguments, surface; page origin and title in
the computer; tables for a query), who runs the agent, the run's goal,
precedents, the Spending Mandate when money is involved. Output (*Zdeněk:
three answers*): `allow`, `ask` or `refuse`, the decisive sentence, a reason.
Order of gates: (1) mechanical scope: connection scope, `allow_mutating`,
action policy, allowed sites, the file hook's deny, the action hook; (2)
read-only annotation → allow; (3) a bound boundary that matches → its kind;
(4) probation → `ask`; (5) exact precedent; (6) the review model; (7) a
person. **One rule everywhere** (*Zdeněk*): an `allow` runs without a card in
chat too, with its inline record; an `ask` is a card in chat and *needs you*
unattended, answered by the person whose access the action uses (owner for
the owner's accounts and computer, the runner for their own). Failure
posture: `ask` when a person can answer, `refuse` otherwise, never `allow`.
Model `agents.action_review.model` (a route in `ai.routes` wins), billed to
`llm_calls` (workload `agent_review`, purpose `action_review`); reads never
reviewed; target p95 under 2 s. Switch `agent_action_review` (rollout,
default off); on, unattended approval keys become *without asking*
boundaries.

**B5. Records.** `agent_action_decisions`: agent, session or run, tool,
argument hash, decision, decided by, decisive sentence, reason, model,
duration; audit `agent.action_review`; shown in the run detail, the
Computer's Uses and the agent's Ledger; exported with OpenTelemetry.

**B6. Instance boundaries and packs.** `agents.boundaries` in `instance.yaml`
(prose, read per call) shown read-only in each builder; `boundaries:` in a
skill's front matter, a package or a template; boundary packs in curated
marketplaces.

**B7. Try a situation and the probation exam.** `POST
/api/v1/agents/{id}/review/try` runs the review on a described situation;
the Preview pane shows decision, sentence and reason. A template's `exam:`
lists situations with expected answers; the builder runs it on Save and
shows the result; a failed exam is shown, not blocking (*call (mine)*).

**B8. Teach a task.** Record in the computer's browser while the owner holds
control: navigations, clicks, typed text (passwords excluded by the vault
extension), as a step list with the page's accessibility snapshot per step,
never screenshots. The recording becomes a **draft skill** (SKILL.md plus a
step file) in the owner's Library with `boundaries:` for the sites it uses
and `needs_logins:` for the sites that asked for one; the owner names and
tests it (a test run performs the steps in the computer and reports each
step), then publishes it like any skill. Recording caps at 15 minutes and
200 steps (*call (mine)*).

**B9. The builder conversation.** `agent_builder_propose` accepts
`boundaries` and `routines`; the builder profile derives the minimal
boundaries from the brief, says what runs without asking, proposes routines
the brief implies, never grants what the brief does not say.

**B10. Existing agents.** Nothing changes until the switches are on. Then the
brief stays the system prompt, boundaries are empty, the review reads the
brief alone, an existing unattended approval becomes a *without asking*
boundary with origin `earned`, and existing agents skip probation (*call
(mine)*; the owner can put one back).

## 9. Part C — how it lands

*Zdeněk: the first local milestone holds all four parts.* Order inside it,
each a PR to `rnd` behind its switch, each verified live in the lab before it
goes ready:

1. **C1 The lab and the computer core.** `scripts/dev/lab/`, the
   `agnes-computer` image, the computers-runner sidecar over Incus,
   `computers` switch, create / start / hibernate / snapshot / reset, the
   runner executed inside the computer, the Computer page with Screen and
   Files, the egress proxy. Done: an owner watches an agent run `docker run
   postgres` on its computer from `http://localhost`.
2. **C2 Browser, logins, sites, hand request.** The desk's Playwright MCP,
   noVNC, Take control / Hand back, the vault extension and saved logins,
   allowed sites, the hand request that parks the run and reaches the phone,
   per-owner computers with assignment and more computers, the capacity cap.
3. **C3 Boundaries, probation, the action review, the ledger** behind
   `agent_action_review`, generalising #5739's judge; cards with Always allow
   and Never; one rule everywhere.
4. **C4 The builder.** Job / Boundaries / Works with / Routines, Advanced
   folded, Try a situation, the conversation proposes boundaries and
   routines, templates with exams, instance boundaries, boundary packs.
5. **C5 Teach a task** into the Library.
6. **C6 Per-agent screens with the shared login store; rehearsal on Shadow
   Runs.**
7. **Phase 2 (committed):** the agent's own identity on the computer; action
   hooks; the multiplayer computer on collaborative sessions; the owner's
   local computer through the macOS app.
8. **Phase 3:** payments on Spending Mandates with single-use cards, after a
   security review.

**Sequencing against the open ports.** *Zdeněk: build the computer anew.*
PR #5741 is a reference: its desk image, vault extension, Playwright MCP
bridge and user docs are reused as files; its per-agent desk model, routes and
tab are not. C3 starts from the judge module as #5739 carries it: merged and
synced into `rnd`, generalised in place; still open, C3's branch merges
#5739's branch; never a second copy.

## 10. Decisions taken on 5 Nov 2026 (Zdeněk)

1. **Branch:** every PR targets `rnd`.
2. **Live chat:** one rule everywhere: what the agent earned it does alone in
   chat too, with the inline record; what it must ask, it asks.
3. **Computer:** per owner, with more computers on demand and agents assigned
   to them.
4. **Probation:** the owner chooses at hire; default on.
5. **First local milestone:** the computer, boundaries with the action review
   and the ledger, the new builder, Teach a task. "Not just a desk: it should
   be able to run Docker on its computer and run something on it."
6. **Review answers:** allow, ask, refuse.
7. **Payments:** phase 3, Spending Mandate plus single-use cards, after a
   security review.
8. **Computer depth:** a full VM with Docker inside, now.
9. **PR #5741:** build anew; the desk image is the base.
10. **Phase 2 commitments:** the agent's own identity, action hooks, the
    multiplayer computer, the owner's local computer.
11. **Docker Desktop:** Zdeněk asked me to raise it; macOS refused the
    settings file from this session, so it stays his.

Open after the answers (section 7.2 settles them as my calls, to confirm):
Incus as the runtime; VM where KVM exists and a system container with
Docker inside elsewhere, including the E2 fleet until a machine-series
change; the word Computer; the Lima lab as the local shape.

Decisions of 7 Nov 2026. Zdeněk's words: "agenti budou mít každý svůj stroj"
and "už se mě neptej a dotáhni s nimi všechno co mají udělat"; he delegated
the open calls to the coordinating session, which decided the details below
with the computers session, recorded as "7 Nov, Zdeněk delegated to the
coordinator".

12. **A computer for every agent (Zdeněk, 7 Nov):** every agent has its own
    computer by default. It is created on the agent's first run, named after
    the agent and owned by the agent's owner; several agents share one
    computer only when the owner assigns them to it; assigning a computer is a
    Settings Change the owner can undo; "My computer" stays the owner's own
    machine, used by conversations without an agent. Item 3 stands for the
    model (per owner, more on demand); this changes the default. *(7 Nov,
    Zdeněk delegated to the coordinator: creation on the first run that needs
    a machine rather than at the agent's creation; when the host has no room,
    by the owner's machine count `computers.max_per_owner`, which counts
    agent machines and defaults to 10, or by free space in the pool below
    `computers.pool_min_free_gb`, the agent uses the owner's shared "My
    computer", today's C1 behaviour, and the owner sees that on the Computers
    page; nothing is lost.)*
13. **Capacity on the R&D host (7 Nov, Zdeněk delegated to the coordinator):**
    the container flavour stays on E2; `computers.max_running` (R&D: 6) stays a
    hard cap answered by the sandbox fallback with its notice, no queue;
    machines sleep after `computers.idle_stop_minutes` (an hour) as today;
    idle machines are deleted after `computers.terminate_idle_days` (R&D sets
    30, owners are told beforehand, the home volume is kept); moving the
    24 GiB loop-file pool, which holds roughly six to ten machines, to a
    dedicated disk of 100 GiB or more is an operator step on the `agnes-rnd`
    host, written in `docs/computers.md` and handed to Zdeněk by the
    coordinator, not done by a session.
14. **Branches and merges (Zdeněk, 7 Nov):** sessions merge their own PRs
    into `rnd` after the local gate; work branches are `claude/rnd-…`, never
    `zs/…` (that prefix rebuilds the GRPN dev image); the R&D instance is not
    reachable from the cloud sessions, so the gate is local (the
    `verify-agnes-app` skill) and the coordinator arranges the check on R&D
    from each PR's message.
15. **Order of the milestone after C1 (7 Nov, Zdeněk delegated to the
    coordinator):**
    the agent's computer first (plan `2026-11-07-computers-per-agent.md`),
    then C2 in three PRs (browser, logins and sites, hand request), C3, C5,
    C6; the builder's forms are the Bot otce and prototype sessions' work,
    fed by the computer and boundary APIs.
16. **Declared Boundaries** (B6; rozhodnuto 7. 11., Zdeněk delegoval): a
    template, a skill, a package or a boundary pack declares `boundaries:`
    as a list of `{kind, text, binding?}` with `kind` `never` or `ask` only,
    at most 12; a declared `without_asking` is dropped, because only the
    owner lets an agent do more (the rule that makes such a Settings Change
    wait on a card). A template's Boundaries are added when an agent is
    created from it, origin `template`, once (an identical kind and
    sentence is not added twice), and the twelve built-ins carry two each,
    taken from their exams. A skill's front matter and a Boundary pack (a
    plugin with `boundaries.yaml`) bring theirs with origin `skill` and the
    plugin id as `origin_ref` when the plugin is attached; detaching it
    retires them (marked `detached:<id>`, so a re-attach brings them back).
    The Action Review adopts them from the agent's current scope before
    every decision and on every read of the Boundaries, under a per-agent
    lock, so any scope writer, a race or a failed save ends with the
    Boundaries matching what the agent holds; an agent that held a plugin
    before the switch was on gets them too (this only tightens, so it does
    not contradict B10). One the owner retired by hand stays retired. A
    template's Boundaries cannot be adopted later (an agent does not record
    its template), so when they cannot be saved the creation fails closed:
    the agent is withdrawn (soft-deleted, its slug rewritten to
    `<slug>--withdrawn-<id prefix>`) and the call answers
    `503 template_boundaries_failed`, so a retry with the same slug, or the
    same chat request, creates it again. Changed 7. 11. (koordinátor, Zdeněk
    delegoval) from keeping the slug reserved, which blocked those retries.
    A data package's Boundaries are set by an admin
    (`/api/admin/data-packages/{pkg_id}/boundaries`, a Postgres-only table,
    since the shared `data_packages` table is frozen on DuckDB) and follow
    the package onto and off an agent the same way, with origin `package`.

17. **The builder proposes Boundaries and routines** (B9; rozhodnuto 7. 11.,
    Zdeněk delegoval): `agent_builder_propose` and both builder turn paths
    accept `boundaries` and `routines` while `agent_action_review` is on,
    sanitised like everything else the model proposes: Boundaries through
    the declared-Boundary parser (never and ask only), routines with the
    schedule syntax the scheduler accepts. The builder's rules ride in the
    per-turn context, behind the switch (the profile's own text is a module
    constant no switch gates), and say what the Chief of Staff's craft says:
    the few Boundaries the brief implies, a line on what runs without
    asking, only the schedules the brief implies, never more than the brief.
    The page shows and saves them; until it does, the proposals are
    returned and ignored, since the page applies only the keys it knows.

## 11. Left to the builder

- Table and column names, migration numbering on `rnd`, argument-class
  normalisation, the review prompt (start from
  `guard_rail_classifier.SYSTEM_PROMPT`), evaluation cases, exam format.
- The computers-runner API surface and its token, the Incus profile for
  computers (limits, nesting, proxy devices for the MCP and view ports), the
  cloud-init template, the image build in `release.yml` with arm64 and amd64.
- The session sync into and out of the computer, and how the per-user
  workspace moves onto it on first use.
- Which builder sections fold under Advanced and in what order, within
  `BuilderShell` (D11) and the UX principles; the trust ladder at phone width.
- The hand request on Slack, Telegram and the macOS app; the step format of
  Teach a task; the issuer for single-use cards (phase 3).
