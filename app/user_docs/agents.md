---
title: Agents
summary: Build a named, focused agent over your own access — its role, the data and tools it may use, its schedule — and run it from chat, the CLI or the API.
section: Building with Agnes
order: 10
requires: agent_profiles
---

## What an agent is

An agent is a narrower version of the chat you already use: one role, only
the data you give it, only the tools you enable. "Revenue analyst", "Weekly
support digest" or "Onboarding helper" are typical agents.

Two rules hold for every agent:

- **It can never see more than you.** An agent works on *your* access,
  narrowed to what you attach to it. If you lose access to a table, your
  agent loses it too, straight away.
- **The builder sees what you see; the agent sees what you attach.** The
  conversation that helps you build an agent works on your whole access, like
  your chat. The finished agent reaches only the data packages, memory and
  files you attach under **Data & resources**, plus the semantic models you
  hold or that belong to an attached data package. Semantic models you hold
  directly are not narrowed by what you attach. A collection you attach
  brings the tables made from spreadsheets and CSV files uploaded to it. Any
  other data you can see in chat but did not attach is out of its reach.
- **It reads and comments on the artifacts you can open.** Artifacts you own,
  that were shared with you or your groups, or that everyone on the instance
  can see are readable by your agent, and it can comment on them after you
  approve the comment, as long as comments are open on that artifact. When
  someone else runs a shared agent, only the artifacts both of you can open
  are in reach, and its comments are posted under the name of the person
  running it. In Slack and team channels the agent does not reach artifacts.
  Live data that depends on who is looking stays unavailable to it; shared
  snapshots can be read. It never edits an artifact it did not publish
  itself. An agent that has no limits set already runs with your own
  sign-in, unchanged. This applies once your administrator turns on agents'
  artifact reach.
- **Outside its scope it says it cannot help**, rather than guessing from
  data it was not given.

{{ brand }} itself is the ordinary chat: every conversation starts with it, it
uses everything you can reach, and it cannot be deleted. It is not listed on
[Agents](/agents), which shows only the agents you build and the ones shared
with you, unless your administrator has switched on the simple agents list
(see [The simple agents list](#the-simple-agents-list)). In the chat's agent
picker it comes first, above **Your agents**; with agent conversations on, a
new chat has no picker and is always with it.

With no agents yet, [Agents](/agents) explains what they are. Describe a job
in a sentence and **Build it** opens the builder with your sentence ready
to send, or start from one of the templates shown below it.

## Creating an agent in conversation

When your administrator has enabled this feature, you can ask {{ brand }} in your own web conversation to create a named agent: “Create an Invoice Helper that checks late invoices using my finance resources.” Describe its lasting responsibility and the data and connections it should use. {{ brand }} saves the agent and gives you a link to its ongoing conversation. You can return to it from [Agents](/agents).

The new agent uses only the resources both you and the agent helping you can already access, narrowed to what you explicitly attach. Creation does not add a schedule or approve unattended actions. A shared conversation, delegated agent or scheduled run cannot create agents for you.

## Creating and setting up an agent

Where your admin retired the agent builder, you make and change agents without it:

- **+** on [Agents](/agents) creates an agent at once and opens its conversation. It is called
  **New agent** and asks what it should do for you and what it should check with you before acting.
  When you answer, it names itself after the job, and the answer shows **Rename** and **Undo**.
  A New agent you never wrote to is removed after a day, so a stray click leaves nothing behind.
- Its first message also offers three templates, with a link to all of them. A template gives the
  agent its role, instructions, tone and greeting; the data and schedule it suggests arrive as a
  card you apply or decline. **Use template** in the template gallery does the same for a new agent.
- The [agent panel](#the-agent-panel) beside the conversation is where you set the agent up:
  - **About**: its name, what it's for and what it is responsible for, its instructions (how it works and
    how it talks to you) and what it checks with you before acting;
  - **Works with**: data and files, skills and plugins, connections, its Git access and, for your
    personal agent, the artifacts it watches;
  - **When it runs**: its schedules and the triggers that start it when another system sends an
    event;
  - **Where you reach it**: web chat, team channels and voice calls.
- Schedules, triggers and Git access are easiest to set up by asking the agent in its chat; it asks
  for a token through a secure card, never in the chat. The panel shows them and pauses or removes
  them.
- Everything else (what it may do in runs nobody watches, which actions it may take, its run
  limits, its instruction history) you change by asking the agent in its chat. Links to the old
  builder open the agent's chat with its panel.
- Asking {{ brand }} in a chat to create or change an agent works as before.

## Building an agent

Where the agent builder is still in use, open [Agents](/agents) and choose **+** (New agent). One window opens:
describe the job in a sentence and **Build it** hands it to the builder,
or pick a template. Templates are grouped as **From your team**, **Yours** and
**From {{ brand }}**, each with what it does, who made it and how many agents
were made from it. Selecting one shows what you get (its role and
instructions) and what you still choose (the data, files and connections it
can use, and when it runs); **Use template** creates your own agent from it.
**Start blank** sets one up from scratch. With the simple agents list on,
**+** asks only for a name instead. You get a copy: later changes to the
template don't change your agent. Nothing is saved until you choose **Save
draft** or **Mark ready**, preview it, or send the builder a message, so
leaving before then keeps nothing and asks nothing unless you typed something.

You have one ongoing conversation with each agent, the same one every time you
open it. Opening an agent you have not talked to yet shows its greeting and an
empty message box, plus up to three suggested first prompts from the data it reaches
when first prompts are switched on (click one to send it; one with a blank to fill in
fills the message box instead); if it is yours and runs on a schedule, its recent results
show there too. Opening the agent prepares its conversation while you write;
it does not send a message or start a scheduled run. The conversation starts
with your first message. It is never replaced or archived. For a clean slate,
start a plain chat with {{ brand }}.

An open agent keeps its actions in its header. If it is yours, **Share…** sits next
to **More actions**, which holds **Edit agent**, **Save as template…**,
**Duplicate** and **Delete…**. The side panel beside its chat shows what the
agent does, its instructions, what it works with, its activity, its outputs and
its schedules (see [The agent panel](#the-agent-panel)).

**Duplicate** in an agent's **More actions** menu makes your own copy with the same
role, instructions, tone and greeting, plus the data you can access. An agent set to
reach all your data, skills, connections or memory stays that way on the copy, where
"all" means everything you can access yourself. Schedules and sharing aren't copied. People an agent is shared with can duplicate it too.

To turn an agent you built into a template, choose **Save as template** from
its **More actions** menu. The template copies the role, instructions, tone and greeting, and
never the agent's data, connections, memory, schedules or sharing. It stays
private until you share it. Saving again under a name you already use creates
another template with the next free name (`-2`, `-3`, ...). Where your admin
retired the agent builder, agents have no **Save as template**, and templates
have no **Update from agent**: templates come from your team and from {{ brand }}.

**Manage templates** in the New agent window opens your own templates. There
you can **Edit** a template's name and description, **Update from agent** to
copy the role, instructions, tone and greeting again from the agent you saved
it from, **Share** it with groups or with everyone after a review, or
**Delete** it. Deleting a template doesn't change the agents already made from
it. If the store's review flagged a template, the template says so and you can't
delete it until an admin resolves it.

The builder pairs a conversation with the configuration. Describe what you
need ("an agent that answers revenue questions from our sales data") and it
fills in the configuration for you, grounded in things you can actually
access. The configuration panel is always editable by hand. The builder also
sees the **Tools for you** check shown in the panel, so you can ask it why a
tool is marked *Not available* and what to do about it; the reason comes from
grants and connection settings, which the builder cannot change for you.

Already written it down? Attach your notes instead of retyping them: use the
paperclip in the conversation, drop the file on it, or paste it in. The builder
reads Markdown, plain text, CSV, JSON, YAML, SQL and log files up to 512 KB
(the first 20,000 characters of a longer file) and drafts the configuration
from them. Pasting a long text works the same way: anything longer than a
message can be (20,000 characters) is attached as notes instead. When the
builder runs as a chat it also takes a screenshot (PNG, JPEG, GIF or WebP up
to 640 KB): paste or drop it in, and the builder opens the picture and answers
about what it shows, such as the tool check in the panel or an error.

The builder reads the file with that one message; when the builder
runs as a chat, the message stays in this conversation's history, which only
you can see. The agent gets only what you save, and nothing is saved until you
press **Save**. A file fills in what is still empty. Where the configuration
already has something, such as instructions, the builder shows what the file
would change and asks: **Replace** or **Keep current**. Anything it wrote can
be undone from the same card, and a file never switches a surface off.

The configuration panel opens with **Identity**, **Data & resources**,
**Capabilities** and **Schedules**. Everything else, including the agent's
address, is under **More settings**, which opens on its own when one of those
settings is already in use. Triggers, approvals, credentials and run limits
appear there once the agent is saved.

The configuration panel's sections:

| Section | What you set |
|---|---|
| **Identity** | Role (one line), Instructions, Tone, Greeting and Name |
| **Data & resources** | The data, memory and files it may reach |
| **Capabilities** | The plugins, skills and connections (MCP servers) it may use. A plugin or skill you attach reaches the agent only while it is in your own stack: install a Store skill, or add a curated plugin, before you attach it. A connection gives the agent that system's tools, for example creating a ticket. Only connections your admin registered and your groups may use are listed. Tools marked "Can change data" also need your admin to allow writes for your groups. Someone you share the agent with gets a connection's tool only if their own groups may use it too (see [Sharing an agent](#sharing-an-agent)). Each connection says what it signs in with — one shared login, the agent's own token, or your own sign-in — and **Give the agent its own token** sets the token right there |
| **Schedules** | Unattended runs on a cadence (see below). Available once the agent is saved |
| **Surfaces** | Where it runs — web chat today; other surfaces can be marked as planned |
| **Triggers, Unattended approvals, Credentials, Execution, Runs** | Owner-only settings for agents that run on their own, and the history of every run. **Credentials** holds the agent's git tokens. Where your admin has turned on GitHub App identities, the git credential can instead be a GitHub App the agent pushes as: install the App on the organization first, then store its private key with `agnes agent credential set <agent> --git-host github.com --allow-repo <owner/repo> --github-app-id <id> --github-app-installation-id <id> --private-key-file <key.pem>`; the builder shows it and replaces its key from a new `.pem` file. A trigger can run the agent only for the deliveries you want: besides an event filter, **Run only when** takes one condition per line on the delivery's content, such as `data.labels[].name contains bot`, and a delivery that fails one starts no run |
| **Boundaries** | Shown read-only: the agent's model and monthly token cap (its own settings, not your admin's; a cap of 0 shows as 0 and blocks every run), your daily AI spend limit and how much of it you have used today, and that sensitive actions need confirmation. When the agent's data includes a table with an access policy or a SharePoint collection, a warning says that a schedule, **Run now** or an inbound trigger runs the agent with your access, and lists what that means for each: a table shows only the rows you can see; a SharePoint collection shows all documents in the collection, or, while SharePoint document-level access is on, only the documents you can open in SharePoint |

The builder's **Name** field takes up to 40 characters. Through the API or
`agnes agent create` / `agnes agent update`, a name is one line of at most
120 characters, without control characters, invisible formatting marks or
invalid Unicode, and a description is at most 500 characters; a request that breaks either rule is
refused and says which. A schedule's name follows the same rule for line
breaks, control characters and invalid Unicode. Accents and emoji remain valid
in these names. Agent template names also reject invalid Unicode.
The monthly token cap cannot be negative. A cap of 0 is a real cap: every run
of the agent is refused, and the Boundaries section shows it as 0 with runs
blocked, not as no cap.

Try it in **Preview** before you finish. Preview is a real conversation with
the agent. Your changes are saved before each message, and the conversation
keeps the configuration it started with: if you change the configuration
afterwards, Preview says so. Choose **Restart preview** to start a fresh
conversation with the configuration as it now stands. If a save fails
before a conversation is running, Preview does not start, says why the save
was refused, and your message comes back to the box. On an agent shared with
you, Preview runs the owner's saved configuration and saves nothing.
While the agent works on an answer, Preview says what it is doing and lists
the tools it has already used in this answer, for example
"Thinking… · ran agnes_catalog, agnes_schema". The list starts again with
your next message.
If the agent asks you a question, Preview shows it as a card: pick an option
or type your own answer and choose **Answer**, or choose **Skip**, and the
agent carries on from there. A tool the agent may only run with your
permission shows an approval card instead, asking a question with buttons
named for what happens, such as **Share** / **Don't share**. If your answer cannot be delivered because too
many of your conversations are open, the card stays, says so, and keeps what
you picked, so you can close a conversation and answer again.

Preview and the builder's own conversation run as chats whenever you have
chat access, and then count against **your daily AI spend limit** — one limit
per person, set by your admin for the whole workspace, covering every chat you
have here. (Without chat access the builder answers through a simpler
assistant that this limit does not meter.) When the limit is used up, both
stop answering until it resets at midnight UTC; **Boundaries** shows how much
of it you had used when you opened the page. It is not the agent's monthly
token cap, which is set on the agent itself.

When you are happy, **Mark ready**. An agent needs a name and a role before
it can be marked ready. Marking it ready does two things: it puts the agent
in the agent picker for new chats, and it **fixes the agent's address** (the
short name scripts and the CLI use to reach it, under **More settings**). While the agent is a draft
the address follows the name; after that it never changes. Until then you
can **Save draft** and come back later.

New addresses generated from names are at most 64 characters, including any
suffix needed to make them unique among your agents. Existing longer addresses
keep working. Saving a draft without changing its name keeps its address too.

## Writing good instructions

The **Instructions** field replaces the default analyst prompt. {{ brand }}
still adds its own data-access rules on top, so write the persona and the
task — not how to query data.

- **Lead with the job.** "You answer questions about subscription revenue
  for the sales team" beats "You are a helpful assistant."
- **Say what to avoid.** "Never estimate a number you did not query. If a
  question is about marketing spend, say it is out of scope."
- **Point at the canonical sources.** "Always use the organization's metric
  definitions for MRR and churn; cite the table you queried."
- **Describe the output.** "Answer in three bullets, then a table. Dates as
  YYYY-MM-DD."
- **Keep it short and specific.** A few precise paragraphs work better than
  pages of general advice.
- **Attach only what the job needs.** A tight scope makes answers faster and
  more reliable, and keeps the agent from wandering into unrelated data.

Then test it in Preview with the questions real users will ask, including
one it should refuse.

{{ brand }} also tells every agent how to talk: like a colleague texting, with
a short line before it starts working and a short answer last that leads with
the result, under about 60 words unless the person asks for detail or the task
needs a table, code or a list of records. Where a reply arrives as one message
(Slack, Teams, the agent API), the agent writes only the answer. The tone you
pick for the agent still applies.

Each earlier version of the instructions is kept, and you can restore one. See
[Instruction history](/documentation/instruction-history).

On instances with voice calls, people can also call an agent. See
[Calling an agent](/documentation/voice-calls).

### Instructions from an artifact

An agent's owner can make the agent follow an artifact instead of the
instructions typed into the agent: in the agent's settings, choose **From an
artifact** under **Instructions from artifact**. The agent then follows the
artifact's latest version in chat, in team channels, in workflow steps and in
voice calls, and each call keeps the version it started with. The agent's
settings list the artifact's Editors, because they are the people who can
change how the agent behaves. The owner
must be able to read the artifact; it does not need to be added to the
agent's data, and the agent cannot browse it through its tools.

To use such an agent, in a call or in chat, you need to be able to read that
artifact yourself. If you cannot, you are told you do not have access to the
agent's instructions, without the artifact being named. If the artifact is
deleted or the agent's owner can no longer read it, the agent stops taking calls and
new chats with it are refused with a message that its instructions are
unavailable, until the owner fixes it.

From the {{ brand }} CLI:

```bash
agnes agent instruction-artifact <slug>                  # where the instructions come from
agnes agent instruction-artifact <slug> --set <artifact-id>
agnes agent instruction-artifact <slug> --clear          # back to the typed instructions
```

## Using an agent

- **In chat:** choose the agent in the agent picker when you start a new
  chat, or use **Chat** on its card at [Agents](/agents). With agent
  conversations on, open the agent on [Agents](/agents) and write in its
  conversation instead; a new chat is always with {{ brand }}.
- **On a schedule:** in **Schedules**, add a run with a name, a cadence and
  a prompt. Cadences are `every 30m` / `every 2h`, `daily 07:00` (several
  times comma-separated) or `cron 0 7 * * 1-5`. Daily and cron times are in
  the schedule's time zone, so "weekdays at 09:00" in `Europe/Prague` stays
  09:00 there before and after a daylight-saving change; the builder uses
  your browser's time zone for a new schedule, and `agnes agent schedule add
  --timezone Europe/Prague` sets it from the CLI. A schedule created before
  time zones existed has none and keeps running in UTC until you give it one
  with `agnes agent schedule edit <agent> <schedule> --timezone <zone>`
  (write its times in that zone). Time zones need the Postgres app-state backend. You can
  pick a skill to draft the prompt for you. A new schedule does not fire
  immediately; its first run is the next tick. Each run executes on your
  identity with the agent's usual scope. An agent can have up to 20
  schedules. **Edit** changes a schedule without losing its history (a new
  cadence counts from the edit, so it never fires a catch-up run), and
  **Run now** tests it once without moving its next run.

- **Ask your agent for one:** in a web chat with your own agent, say what
  you want and when, for example "warn me every working day at 9:00". Where
  the chat card is switched on and your approval level for that agent is
  **Everything** or **Everything except critical**, the schedule is created at
  once in your time zone and a card under the agent's reply shows it (the
  cadence, the next runs and the full prompt) with **Undo**. Undo deletes it
  again; only you can press it, in your browser. At **Always ask** the agent
  writes a proposal instead: the card (or, without the chat card, a link to the
  proposal page) shows the same terms, and nothing is scheduled until you press
  **Create schedule**, or **Decline**. A proposal expires after a day. The
  agent must be ready (not a draft or paused), and this works in a web chat
  only, not in Slack, Teams or a scheduled run. Your time zone is the one in
  your personal agent settings, else the instance default. In a chat with the
  default assistant (a new chat, not one of your named agents) you can ask the
  same way, for example "send me the actual ARR every morning". Each run of
  that schedule then shows as a run card in the chat where you asked for it,
  and a later change to it from another chat moves its next runs there. If you
  delete that chat for good, the next run opens a new chat named after the
  schedule and its runs show up there.

- **Ask your agent to change them:** where the chat card is switched on, say
  in plain words what you want about the agent's schedules: "move the morning
  report to 8:16", "pause the weekly digest", "resume it", "delete the Friday
  check", "run it in Prague time". The agent looks at the agent's schedules
  first; if your words could mean several, it asks you once which one. At
  **Everything** or **Everything except critical** the change is made at once
  and the card under its reply says what was done (Changed, Paused, Resumed or
  Deleted) with each changed field as before and after, and **Undo**. Undo
  puts the earlier terms back, resumes what was paused, pauses what was
  resumed, or brings a deleted schedule back as a new schedule (its earlier
  run history stays with the deleted one). If the schedule was changed again
  after that, Undo changes nothing and says so; change it on the Agents page
  instead. At **Always ask** the card is a proposal: press **Apply change**,
  **Pause**, **Resume** or **Delete schedule**, or **Decline**, and nothing
  changes until you press the button. If the schedule was edited after a
  proposal appeared, or the agent proposed again for the same schedule, the
  card says so and has no buttons: ask the agent again. The list on the Agents
  page updates by itself. A deleted schedule stops future runs; a run already
  queued or running finishes and the run history stays. Pausing and deleting
  also work while the agent is paused.

**Results in your conversation.** When automatic scheduled results are enabled,
a successful check saves its final answer in your main conversation with the
agent, even while the chat is closed. You can ask about that result in your next
message. Delivery reuses the saved answer; it does not ask the AI to generate it
again. Automatic result delivery stays inside Agnes.

You see one saved result if delivery has to retry. Earlier progress updates
remain separate. The saved message replaces its temporary result card once it
loads; **Show in chat** finds that message, and **Copy answer** and **Save as
artifact** act on the result itself. Reloading keeps the saved result and its
link to the run. If posting is delayed, the completed run
still keeps its answer in **Run details**. A posting problem does not repeat
the check.

**When a schedule needs you.** A scheduled run that failed, asked you a question
or had a tool call refused while nobody was watching adds to the count beside
[Agents](/agents). On [Agents](/agents), **Needs you** lists the agents with
such a run, and **Scheduled** lists every agent that has schedules by its next
run. A run whose time passed without it starting reads **Late** with the time
it was due; **Due now** means it is about to start. A mark before the time
means that agent's own schedules are failing, asking you or running too long.

Open the agent and each scheduled run shows up as a card in its conversation,
with one next step:

- **Run again** for a problem that is usually temporary (the model was busy,
  a restart). The card says what went wrong. A run that a server restart cut
  short says "Interrupted by a server restart before it finished. Run it
  again." Agnes cannot tell how far such a run got, so if it was buying
  something or sending messages, check those before you run it again.
- **Answer** opens a run that asked you something, with its question and the
  conversation it had.
- A run that asked a contact, not you, is not counted: it finished with a
  question, the contact answers it, and the task carries on from the answer.
  It does not clear an earlier failure of the same schedule.
- **Allow the tool it needed** opens the agent's Unattended approvals on the
  refused tool.
- **Raise the run budget** / **See its monthly token cap** open the part of
  the agent that sets them; a cause only an admin can fix says so.

When one of your own agent's schedules has a problem you have not handled, the
same notice with the same next steps sits at the top of its conversation, under
the header, so you can fix it on a phone without opening the agent's panel.
Mark it as handled with the × beside it. In the panel's **Schedules** list a run
that waits for a tool approval reads **Needs you** with **Allow the tool** or
**See why**.

**Run details** on a card opens the run in the agent's panel, with what
happened and its full conversation. **Continue in chat** there opens that
run's conversation in chat, so you can pick it up where it stopped and reach
the files it saved under **Outputs**. The panel's **Activity** card lists the
agent's recent runs, and its **Schedule** card lists the schedules, each with
**Run now** to test it once without moving its next run.

A run that reaches its run budget stops there: the conversation says the
run budget was reached, and the run is recorded as failed for that reason, so
it is never filed as a generic engine error. Raising the budget is the fix.
Each answer the agent asks for is cut to what is left of its run budget,
counting the exact size of what the agent sends when the budget is tight, so a
run stops within its budget instead of overshooting it with one long answer;
when not even a short answer fits, the next call is refused. When some of the
agent's runs stopped at a budget in the last 7 days, **Execution** says how
many under **Run budget**, with **Raise budget**: it shows the limits that
apply, what one answer of the agent's model can cost at most, and quick picks
of 1, 2 and 5 USD. The new run budget applies at once to the agent's chats and
schedules and to the next runs of every workflow that uses it, active ones
included; a step that is already running keeps the budget it started with. An
amount above what your admin allows cannot be saved.
An agent that has used up its monthly token cap is refused too: a new run
fails quickly, before the AI is asked anything, but as a general error.
Raising the cap or waiting for the next month is the fix. A cap of 0 is always
used up, so every run is refused until the cap is raised or removed.

A later successful run clears a schedule's earlier failures on its own, and
its card then reads "fixed by the next run". The failed runs stay in the
agent's run history.

A scheduled run that has been queued or running for more than an hour may be
stuck. It counts as needing you too, in the count beside [Agents](/agents) and
under **Needs you**, until it ends or you **Stop** it on the agent. If you
have dealt with it another way, **Dismiss** it on the run. Dismissing is
remembered on every device and covers only that run: a later run that gets
stuck asks again, and how this run ends still reaches you, so if it then
fails, that failure needs you as usual.

If the agents page tells you that you cannot chat yet, web chat has not been
turned on for any of your groups — ask an admin.

## Fixing a run that failed or waits on you

A failed run or one that waits on you offers a one-click fix (Retry, Allow tool, Sign in again) on its card inside the conversation, and the same fix in your [Inbox](/inbox), so a run that needed a tool or lost a sign-in can be fixed where you read about it.

When {{ brand }} has no row of its own on the Agents page, a link to one of its runs shows that run's details in a panel on the Agents page: how it ended, when, what it cost and what it did.

## How an agent looks

Where your admin has turned agent looks on, each named agent appears as a small bot with its own colour and shape, and an accessory that shows its role. {{ brand }} picks a look from what the agent is for and keeps it different from your other agents. The bot also shows what the agent is doing: thinking, working, waiting on you, failed or paused.

To choose a look yourself, open the agent's menu and pick **Change look…**, then a shape and a colour. **Let Agnes choose** hands the choice back. Only someone who may edit the agent can change its look. If you prefer less motion, your system's reduced-motion setting keeps every bot still.

## Which tools will my agent get?

An agent's tools from connected services (passthrough tools) depend on who is
running it: your groups' grants, whether the connection signs in with your own
account, and whether you have connected it. [Agents](/agents) shows a
**Tools for you** section for each agent, and `agnes agent tools <agent>`
prints the same list. Use `--json` to see tool and connection names
shortened with an ellipsis in the table. Every tool is one of:

- **available** — the agent can use it for you;
- **limited** — it is offered but a call may be refused, for example because
  you have not connected your own account to that service, or because the tool
  needs approval and, on an unattended run, has not been approved in advance;
- **unavailable** — the agent does not get it, with the reason.

Each tool that is not available carries a short reason and what to do about
it. Tools you cannot be told about (a service you have no access to) are only
counted: "N more tools are unavailable; the agent's owner can say why". A
message that says the tools could not be checked means the check itself did
not run, which is not the same as having no tools. The check covers
passthrough tools only. Where the check does not apply to the chat engine an
instance runs, the page says "not checked" instead of a list.

An Admin can look at the same list for a named person with
`agnes admin mcp effective-tools <agent id> --user <email>`. It only reads: it
starts no run, uses no sign-in of that person and is recorded in the audit
trail.

## How your agent looks

When your administrator turns on agent looks, each named agent you see is
drawn as a small glass bot with its own colour and one of six shapes, so your
agents are easy to tell apart in lists and chats. Agnes picks the look for
you and avoids repeating a colour and shape you already use on another
agent. The bot's face and motion show what the agent is doing:
thinking, working, waiting for you, failed or paused. In lists the bots stay
calm and only look around when your pointer comes near; with reduced motion
turned on in your system settings they stay still. A browser without WebGL
keeps the plain round avatar.

To choose the look yourself, open an agent you own on [Agents](/agents), open
its **⋯** menu and pick **Change look…**. Pick a shape and a colour, check the preview and
select **Save look**. Your choice stays until you change it. To hand the
choice back, open **Change look…** again and select **Let Agnes choose**.

Only the agent's owner can change its look, and the default agent keeps
Agnes's own mark. Choosing a look by hand needs an instance that stores app
state in Postgres; on other instances Agnes still picks a look, but
**Change look…** is not shown.

## Sharing an agent

Only a ready agent can be shared, so the people you share it with always get
something finished. On a draft, **Share** opens the Share dialog as usual and
changes nothing until you save. Saving with a new group or Everyone marks the
agent ready first (it needs a name and a role), then shares it; Cancel leaves it
a draft. To let a few colleagues try an agent first, mark it ready and share it
with a small group. A ready agent that is shared, or has a share request
waiting, can't go back to draft until you remove those shares.

An agent shared with one of your groups appears on [Agents](/agents) under
**Shared with you**, apart from the agents you built. Each card names its
owner and how it reached you (`Dana Novak · via Sales Ops`, or `shared with
everyone`). You can chat with it, but only the owner can change or delete it,
or dismiss its runs that are asking for attention, so a shared card has no
menu. An agent shared with you before it was ready shows as
**Draft · may still change**. Its **Chat** button opens [Chat](/chat) with
the agent's name at the top. If the share was removed or the agent was
deleted, Chat says "Agent unavailable or you lack access." and stays on your
usual chat.

Open a shared agent to see its **About** page. It is read-only and tells you:

- **What it does**, and how it opens a conversation.
- **What it answers with**: the data, skills, connections and memory it is
  limited to. It answers you only from what you can see yourself: anything
  outside your own access is counted ("1 collection you can't see"), never
  named, and the agent cannot read it in your conversation.
- **Where it acts as the owner**: a connection that runs under the owner's
  login says so, because what you change there is changed under their account.
- **Which tools are not available to you**, and why.
- **How it's instructed**, collapsed, in the owner's own words.

**Preview** on that page runs the saved agent, and **Chat** starts a
conversation. If the owner's account is deactivated the agent is paused: it
starts no new chats, turns or calls until an admin transfers it to someone else
or deletes it, and its About page and past conversations stay readable. Its
schedules start no runs and show **Owner deactivated**, and a delivery to one of
its triggers is refused with `403 agent_owner_deactivated`; both resume when the
account is active again or the agent has a new owner.

To share one of your agents, open **Share** from the card's **⋮** menu, from
the sharing status on the card, or from the builder header. Search for a group
under **Add a group**; you can share only with groups you are in, or with
everyone. **Who can use it** lists the groups that have the agent, are waiting
for approval, were declined, or are about to be added. Nothing changes until you
save, and the line next to **Save** says what saving will do.

- **Instant or waiting.** If you are an admin, or your instance has no
  approval step, a group you add gets the agent when you save. Otherwise it
  waits for an admin to approve it, and the card shows it as waiting. Groups
  that already had the agent keep it meanwhile.
- **Everyone already covers it.** Once an agent or template is shared with
  everyone, a group request on it has nothing left to approve: it closes on its
  own, without a decline, and the group no longer shows as waiting.
- **You are told.** An approval lands in your Inbox under Updates. A decline
  waits in **Needs you**, one item per agent with the admin's reason, until you
  ask again or dismiss it. Email or chat follow where your instance has those
  set up.
- **Remove or withdraw.** **Withdraw** cancels a waiting request; **Remove**
  takes the agent away from a group when you save. Either can be undone before
  saving. A group an admin added is shown locked; only an admin can remove it.
- **Declined shares say why.** A declined group shows the admin's reason, with
  **Ask again** and **Dismiss**.
- **Edits reach colleagues right away.** People you share with use the
  current version of the agent, so a change you save applies to them
  immediately.

In chat, in a Slack channel bound to the agent, through the agent API and
when another agent delegates to it, colleagues use the agent with their own
access, never yours. In a bound Slack channel, each person who mentions the
agent gets their own conversation with it, and its reply is posted in the
thread for everyone in the channel to read. A channel answer uses only data
that the person who mentioned the agent can read, that the agent's data
includes and that every person on the instance can read. Data limited to
certain people, such as a table with an access policy, a SharePoint collection
read by document permission, or a connection that signs in with a person's own
account, is not used there; the agent offers to answer in a direct message
instead. The first reply in a new thread of a bound channel says so. A scheduled run is the only way
the agent runs as you, and only you can schedule or start one. For each person
it reaches only what you attached **and** that person can see themselves: a
colleague who cannot open a table you attached gets no answers from it through
your agent, and one who can open it, through a data package or a collection
of their own, gets answers from it. The same holds for collections, memory
domains and plugins your admin curates. Store skills you attached and the
agent's instructions travel with the agent. Connections follow the same rule: a
colleague gets a connection's tool only if your groups and theirs may both use
it, and a tool that changes data only if both may make changes there. The
sign-in setting below decides whose login a call uses, never who may make it. Admin
rights do not carry through an agent either: an admin using an agent you shared
gets only the access their groups grant, the same as anyone else.

**Its memory stays yours unless you share a note.** A colleague's runs see
only the notes their own runs wrote, plus the notes you chose to share. A note
the agent saved while you ran it can hold data that colleague cannot see, so it
does not reach them until you share it. See [Agent memory](#agent-memory).

The same goes for **Capabilities**: when someone chats with an agent you
shared, its connections reach only the tools that both you and they may use
there. A connection with one login for everyone works for them straight away,
once their groups may use the tool. A connection where each
person signs in with their own login offers three choices under
**Capabilities**:

- **Their own account** (the default): whoever chats with the agent signs in
  themselves. Someone who
  has not connected their account yet is told where to do it.
- **My account**: they act as you, so anything they change there
  changes as you. They still get only the tools their own groups may use.
- **Nobody else**: nobody but you gets that connection's tools in this agent.

Whoever runs an agent, its owner included, is warned about the passthrough
tools that are missing or limited for them, with the reason. The warning is
labelled **Passthrough tools, checked at run start**: it is one snapshot taken
when the run starts and then reused everywhere — the note at the top of a new
chat, the agent's card and the connection rows on [Agents](/agents),
`agnes agent show <id>`, the result of `agnes agent ask` (printed before the
answer), a scheduled or triggered run's result, and the agent's own
instructions, so it says so in its first reply instead of promising a step it
cannot take. It is not refreshed during the run and it does not cover built-in
tools. A tool or connection your groups may not see at all is counted, not
named. If the check itself fails, every one of those places says so; that is
never the same as "everything is available".

A run started by an inbound trigger or by an artifact watch works from text that
someone else wrote. It can read with your access and report to you, but
approvals made in advance and approval levels never apply to it: it cannot change
settings, create schedules or agents, write memory,
use web access or tools of outside servers, or spend from a wallet. If a task it
opened continues in a later run, that run is held to the same limits. It never
runs in the agent's computer: it runs in an ordinary sandbox, so it cannot use
the computer's open internet or its disk shared with later runs, and no web
search or fetch of the AI provider reaches it. A question it asks you waits for
you; it is never handed to your backup or up your manager line. A run that was
not started by outside text cannot take over such a task and does not see the
text it holds: the task shows only its state. It can still post to your
conversation, ask one of your contacts and wait. Scheduled runs and **Run now**
are not limited this way.

In the chat, the general chat and any agent that uses every connection never
show a warning when a conversation starts: when you ask for something that
needs a service you have not connected, the reply shows a **Connect** card for
it; once you have connected it, send your message again. Where your instance
lets you set up connections from the chat, a conversation with the general
chat also has **Connections** in the chat box's **+** menu, listing which
services it can use for you. An agent that works with connections its owner picked shows
one quiet line above the conversation when one of them does not work for you,
for example "Slack isn't connected yet" with **Connect**, which signs you in and
brings you back to the conversation, or "Some of this agent's tools aren't
available to you" with a link to the agent. Hover the line for the details.
Dismiss it with the x and it stays away for that agent until something else
stops working; connecting one of the services it named does not bring it back. Tools that change data your groups
may not change, or that need approval in advance, are not part of that line:
the agent says so when a request needs one and offers a draft instead.

On an unattended run (the API, a schedule or a trigger) nobody can approve a
tool that needs approval, so such a tool shows as **limited** until the agent's
owner has approved it in advance. Which tools need approval depends on the
engine the instance runs agents on: on the default engine, a tool that changes
data; on the Docker engine, every connected-service tool, including read-only
ones, unless your admin marked the tool read-only and turned on read-only
connected tools running without asking. On the Docker engine an agent can reach an Agnes tool in two ways; a tool
approved in advance counts for both, so a scheduled agent does not stop on a
card for it. On a chat, whether someone can approve it depends on who is connected
when the tool is called, so no approval state is shown. The Docker engine gets
the same check as the default one, and the list matches the tools the agent
really starts with.

**Runs of a shared agent.** Everyone who may use a shared agent sees its
list of runs, but what a run was asked and answered is shown only to the
person who started it, to the owner, and to admins. For a run someone else
started you see that it happened, its status and when it ran — not its
question, answer, errors or cost. As the owner you see every run in that list;
the full record of what a run did (below) you see only for runs that ran as
you.

A token you gave the agent itself for a connection is the agent's own and
is used for everyone, whatever you choose, though each person still gets only
the tools their own groups may use. From the command line:
`agnes agent sign-ins <agent> --mine <connection>`, `--only-me <connection>`
or `--each-person <connection>`.

## The simple agents list

Where your administrator has switched on the simple agents list, the list on
[Agents](/agents) starts with Agnes, on her own above the others with a star
on her picture, because she is your default agent. Opening her shows your one lasting
conversation with her in the middle of the page; it stays there and never
shows among **Chats**. Below her are your other agents in one list, ordered by
the newest message from you or another agent, its opening message, or the
newest finished run: an agent that just received work, such as a handoff, or
that Agnes just created for you, moves up under Agnes.
Changing an agent's settings doesn't move it. Each row shows the agent's
picture, name and a one-line preview of its last message. A dot and a bold
name mean it posted something you haven't read yet, including the greeting of
an agent Agnes created for you; opening the agent clears it. A separate mark shows when it needs you: a question, a failed run or one
running too long. The **⋯** menu, or a right-click on the row, has **Mark as
unread** (**Mark as read** while it is unread) and, on your own agents,
**Rename** and **Delete**. **+** asks for a name, and Enter creates the agent
and opens its chat; with no name it gets one. The magnifier next to **+**
opens a search box. The list shows no hint about **Admin → Agents** to
admins.

In this list, agents other people shared with you show only once you add
them or write to them directly (in chat or a Slack or Teams DM), so it holds your own agents and the shared ones you
use. **Shared
with you** at the bottom of the list says how many agents are shared with you
and how many of them are in your list; it opens all of them, each with
**Add** or **Remove**. Click an agent's name there to open it without adding
it. A shared agent in your list has **Remove from your list** in its **⋯**
menu, and a shared agent you opened from a link has **Add to your list** in
the menu at the top of its page. Removing an agent from your list changes
only your list: the agent stays shared with you, its link still works and you
can still reach it in chat, Slack or the CLI; writing to it again does not
bring it back, only **Add** does.

## The agent panel

The panel beside an agent's chat on [Agents](/agents) is a narrow column of
small cards. A card shows only once it has something in it:

- **About**: open from the start. **What I do** (one line on what it is
  for), its instructions and **Asks before**: which of its actions wait for
  your approval. Asks before applies to you only, also on an agent shared
  with you. Click What I do or the instructions to edit them (a pencil shows
  when you point at them), then click away to save; Escape keeps the old
  text. Pick another Asks before and it saves at once. **Undo** in the
  message that follows puts the earlier value back. To rename the agent, use
  **Rename** in its row menu in the list. When you
  change the agent from its chat, the card shows the new values right away.
  **Edit agent** opens all its settings, including its monthly token cap.
- **Works with**: the data and connections the agent uses. Its header says
  how many connections need you to sign in again, for example *2 to
  reconnect*.
- **Activity**: the agent's recent runs. Click one to read its details in the
  panel; **Runs** takes you back.
- **In progress**: work handed between this agent and your other agents that
  is still running or waiting for you.
- **Outputs**: files from this conversation and from the agent's runs. An
  image from this conversation shows a small preview; click a file to open
  it.
- **Schedule**: when the agent runs on its own. For your own agent, each
  schedule's **⋯** menu has **Run now** (also for a paused schedule: it runs
  once and stays paused), **Pause** or **Resume** and **Delete…** (it asks
  first). With more than six schedules a search box finds one. Your default
  agent gets the same card where it is listed on Agents (the simple agents
  list with lasting conversations); **Manage schedules** and **Edit…** open
  the agent builder, which the default agent does not have.
- **Spending**: for the person who funds it, the agent's Spending Mandate and
  how much of it the agent has spent this period.
- **Where it belongs** and **Responsibilities**: where [People](/people) is on,
  who the agent answers to, its backup and what it answers for. The agent's owner
  changes them here. Where the agent builder is retired, the Responsibilities
  sit in **About** as **Responsible for**.
- **Admin tools**: for an admin, on their own agent. Turn it on and the agent
  can read and change what needs admin rights, with your admin rights, in your
  own conversations with it; some changes ask you on a card first. Nobody else
  who talks to the agent gets them. Your default agent starts with admin tools
  on, every other agent with them off. Only an agent with access to all your
  data, connections, memory and plugins can have them; on a narrowed agent the
  card says so. The change reaches an open conversation with your next
  message, and an agent without admin tools tells you where to turn them on
  when you ask it for an admin task. Where the agent builder is retired, the
  switch is a row in **Works with**.

A run that is still going has **Stop** in its details, for the agent's owner
when the instance allows stopping runs; it asks first and the run ends at its
next safe point.

Click a card's title to fold it; it stays folded the next time, and a folded
card shows a short summary beside its title, such as when the agent runs. The
panel button in the chat header hides the whole panel until you open it again,
and Agnes remembers that too. On a narrower window the panel opens over the
chat instead, with its own **Hide panel** (×).

## One lasting conversation

Where your administrator has turned it on, you keep one lasting conversation
with each agent instead of starting a new chat every time. See
[Talking to an agent in one conversation](/documentation/agent-conversations).

## Your personal artifact agent

If your administrator has turned on the personal artifact agent for you, you
get one agent of your own that you did not build: **My artifact agent**. An
administrator can offer it to some groups only; if you are not among them, its
page is not shown and `agnes artifact follow` answers that it is not available
to you. Your follows, rules and the agent itself are kept, and it carries on
when you are included again. It appears on
[Agents](/agents) once you follow an artifact, belongs to you alone and cannot be
shared or deleted; to stop it, pause it in **Agent settings**. It reads the changes on the artifacts you follow, in the background,
using only what you can read, and sends you a message in {{ brand }} when
something matters to you. Most changes need no message. It never edits an
artifact and never changes its own instructions because a comment or a
document says so.

**Mentions and shares reach you once.** When someone mentions you or shares an
artifact with you while your agent is on, you get one notice in {{ brand }}
about it: your agent's message, or, when it has not written to you about it
within about five minutes, the usual mention or share notice. You never get the
usual notice twice; a message from your agent that is also about other changes
can mention it again. The
email arrives as before. If your agent is paused or its allowance for the month
is used up at that moment, you get the usual notice and the agent leaves that
mention or share alone, also after it resumes.

Where your administrator has turned on
[standing instructions](/documentation/standing-instructions), your rules are
standing instructions instead: the agent records what you ask at once and there
is nothing to confirm. Otherwise, to tell it what matters to you, chat with it
and ask: "tell me when the pricing
artifact changes". It proposes the rule and you see the exact wording. The rule
only takes effect when you confirm it yourself, outside the chat: run
`agnes personal-agent rules` to list your rules and the proposals waiting for
you, then `agnes personal-agent rules confirm ID` to apply one or
`agnes personal-agent rules reject ID` to drop it. The agent cannot confirm its
own proposal. To remove a rule, ask the agent in a chat to propose its removal
and confirm that the same way.

Chatting with it uses the same model as your other chats; its background work
uses a low-cost model your administrator chooses. If it cannot decide about a
change after two tries, it counts the change in your digest as not worth a
message, so you can still report it as missed.

It is paused when you pause it (`agnes artifact follow settings --pause`) and
also while its allowance for background work this month has too little left
for another wake; the settings say which. When the allowance runs out you get
one notification that month, and the agent tries again every 15 minutes, so it
resumes on its own when your administrator raises the allowance or on the 1st
of the next month. Your daily digest still arrives meanwhile. Nothing is lost
while it is paused: it picks up where it stopped. It has no daily message
limit; if it messages you too often, tell it in a chat what you want to hear
about. `agnes personal-agent runs` shows each of its recent wakes,
how many changes it messaged you about and how many it left alone.

**Your daily digest.** Once a day, at the time and in the time zone you choose,
or your instance's defaults until you choose, your agent sends one digest with what it
parked for you and a short list of the changes it judged not worth a message.
When your agent writes to you in a conversation, the digest is posted there in
full, with links to the artifacts; otherwise you get one notification. You can
also read it at [Your artifact agent](/me/personal-agent), which also shows
the agent's state, this month's spend, your rules, its latest wakes and your
settings. The agent builder's **Schedules** section for this agent also names your
digest time and links to these settings. A digest posted in your conversation is checked against what you can
read at the moment it is posted, and stays in the conversation afterwards. The
digest on [Your artifact agent](/me/personal-agent) is checked every time you
open it: something you lost access to is only counted as no longer
available. Ask your agent "what did you skip?" or to "show the rest" to go
through what a digest left out. If the agent left alone a change you wanted to hear about, press
**Report a missed change** next to it, or run `agnes personal-agent missed
EVENT_ID`; `agnes personal-agent digests` lists them. Set the digest time on
the same page and pick the time zone from the list (choose the instance default
to go back to it), with `agnes artifact follow settings --digest-time 11:00
--timezone Europe/Prague` (`default` instead of a value goes back to the
instance default), or just tell your agent in a chat, for example "send me the
digest at 11 Prague time": it works out the time zone, tells you which one it
picked and changes the setting after you approve the change. Asking what your settings are,
such as "what is my digest time?", needs no approval. The same works for following:
"stop following the Q3 pricing artifact" makes the agent find it, ask which one
you mean if several match, and unfollow it after you approve; it is not followed
again automatically until you follow it again.

**Suggested chats.** When a change deserves a deeper look, the agent can offer a
draft request instead of doing the work itself. The notification then opens a
chat with your agent and the draft already typed in the message box, marked as
the agent's suggestion. Nothing runs until you send it, so you can edit it or
close the page.

## Agent memory

An agent can keep a private notebook of things it has learned, separate from
your organization's shared knowledge. You (its owner) review the whole
notebook. How it writes is set per agent:

| Mode | What happens |
|---|---|
| `off` | The agent cannot write memories. |
| `propose` (default for an agent you create) | New memories wait for your approval; only approved ones are used in future runs. |
| `auto` | New memories take effect immediately. |

Keep `propose` unless you have a good reason. An agent that reads untrusted
content could otherwise be tricked into remembering something harmful and
carrying it into every future run.

Your default agent is the exception: its notebook holds what the chat
remembers about you, and it saves automatically unless you choose otherwise
on [Settings › My memory](/settings/memory). See
[What the chat remembers about you](/documentation/chat-memory).

An agent you own also reads those notes about you, in conversations that are
yours alone; it cannot add to them. Agents other people own never receive
them.

**Who a note reaches.** Every note records whose run wrote it.

- Your own runs use the notes you shared and the notes your own runs wrote. A
  note a colleague's run wrote does not reach your runs until you share it; you
  still see it in the notebook and can share it.
- A colleague you shared the agent with gets the notes their own runs wrote,
  plus the notes you shared. Notes from your runs or from other colleagues' runs
  do not reach them.
- A conversation with more than one person in it gets only the notes you
  shared.
- Share a note with `agnes agent memory share <slug> <memory-id>` once you have
  checked that it holds nothing a colleague should not see; a shared note
  reaches everyone who runs the agent, like its instructions.
  `agnes agent memory unshare` takes it back. Agent notebooks need a
  Postgres-backed instance.
- Only an agent's notes can be shared. Notes about you, kept by your default
  assistant, stay yours, and a note that came from your knowledge repository or
  from a private note is never shared with anyone.
- Where your organization has turned it on, you can suggest an active note for
  everyone without giving it up: `agnes agent memory promote <slug> <memory-id>`
  shows a general statement drafted from the note, without names, and sends it
  to your organization's reviewers once you confirm it (`--statement` writes your
  own). Only that statement leaves the notebook, and the note stays as it is.
  `agnes agent memory list --json` shows whether it is still under review, was
  shared with your organization or led to a correction, and
  `agnes agent memory withdraw` takes back a suggestion that is still waiting.
- A note from before this rule counts as written by whoever had the
  conversation it came from, and a note with no conversation counts as yours.
- A scheduled run runs as you, so it uses the notes you shared and your own.
- An admin can open an agent's notebook and sees only the notes you shared,
  never the notes kept for one person. Nobody but you can open your default
  agent's notebook; an admin sees only how many notes you have and can erase
  them.
- In a Slack channel bound to the agent, replies are posted in the thread and
  everyone in the channel reads them, so a channel conversation uses only the
  notes you shared — even when you are the one who mentions it.
- A conversation reads the notebook when it starts, so sharing or unsharing a
  note reaches a colleague's next conversation, not one already running.

**What your agents are taught.** When your organization has turned it on,
{{ brand }} also learns from conversations with the agents you own and keeps
what it learns with that agent: a correction someone made, a definition someone
taught it. Each one becomes a note in the agent's notebook, with the date of
the conversation it came from, and every run of the agent uses it once it is
active. With the agent's mode on `propose`, every note waits for you to
approve it. With `auto`, a note is saved on its own only when a separate check
of the note alone finds that it describes the work (a definition, where data
lives, how a figure is computed), is not an instruction, is not about a
specific person and touches no sensitive topic; any other answer, or a check
that fails or cannot answer, leaves the note waiting for you. One item in your
[Inbox](/inbox) per agent says how many lessons it learned in the last week
and how many wait; review them with `agnes agent memory list <slug>`, and a
note saved this way is listed as saved automatically. You see the note itself, never who said it. A note meant for the whole
organization, with no personal details in it, also goes to your organization's
review, marked with the agent it came from, so a note nobody approves here is
not lost. Delete a note and it is not proposed again. When someone's data is
erased, every note from their conversations that you did not approve yourself
goes with it, including one saved automatically. Conversations
with your own default chat are not affected, a Slack channel thread teaches the
agent nothing, and an agent whose mode is `off` keeps nothing.

Other agents have no memory page yet (your default agent's notes are on Settings › My memory): you review them, and see the current mode
(`agnes agent show <slug>`), with the CLI commands below. The listing shows who
wrote each note and whether it is shared. The mode itself is changed through
the agent API (`memory_write_mode`).

## Running an agent without the knowledge graph

On an instance that reads documents into a knowledge graph, every agent can
use it by default. An agent's graph mode turns that off for one agent while
everyone else keeps it:

| Graph mode | What happens |
|---|---|
| `all` (default) | The agent gets the knowledge graph tools and the instructions on when to use them. |
| `none` | The agent gets neither, and a knowledge graph tool called by name anyway is refused. |

`all` never turns the knowledge graph on where the instance has it off. Set
the mode with `agnes agent create … --graph-mode none` or
`agnes agent update <slug> --graph-mode none`, or through the agent API
(`graph_mode`); `agnes agent show <slug>` prints the current mode. A mode of
`none` needs a Postgres-backed instance.

## Running an agent without a sandbox

Every run of an agent normally starts a sandbox with a shell, files, skills
and plugins. An agent that only needs to look things up and act
through {{ brand }}'s own tools (query data, search documents, read and
comment on artifacts, call a connected system) can skip it. Choose where its
unattended runs execute under **Runtime** in the builder's **Execution** section:

| Runtime | What its runs get |
|---|---|
| Sandbox (shell and files), the default | A sandbox per run, with a shell, files, skills and plugins. |
| Tools only (no sandbox) | No sandbox: the run starts at once inside {{ brand }} and can use only the tools the agent can reach. There is no shell, no files, no skills or plugins, and no web search. |

Tools only applies to the runs nobody watches: the agent API, schedules,
triggers and a hand-off from another agent. Chatting with the agent, on the
web or in Slack, always uses a sandbox. A run on tools only reaches exactly
the data and tools it would reach in a sandbox, a tool that asks for approval
still needs one of its unattended approvals, and its runs, transcript, budget
and costs show up in the same places. Your daily spend cap, message rate and
the number of runs you may have going at once apply as they do in a chat. The
agent's model must be a Claude model. A run that needs a spending mandate
always uses a sandbox.

The choice is offered only where your admin has turned on the in-process LLM
runtime. If it is turned off later, an agent set to tools only runs in a
sandbox again until it is turned back on. The same setting is
`agnes agent update <slug> --runtime tools` (or `--runtime sandbox`), and
`runtime` in the agent API; `agnes agent show <slug>` prints it.

Your admin can also turn on **shadow runs**, which measure whether a cheaper
model would answer as well as the one your agent uses. Some runs of agents on
tools only, the ones that only read, are then repeated in the background on
other models after the real answer is delivered, and a model compares the two
answers. A shadow run can only read: it changes nothing, is never delivered or
shown to you, and does not count toward your daily spend or the agent's
budgets. Admins can see its answer and the comparison, and the results per
model with `agnes admin telemetry shadow-runs`. A private
conversation, or one that read your Personal Knowledge Repository, is never
repeated, and when a conversation becomes private later, the answers kept
from its shadow runs are removed.

Where your admin has turned on **Route AI calls by task**, an agent on tools
only can also have its answers **reviewed before delivery**. Under **Review answers
before delivery** in the Execution section, choose Off (the default), Runs
nobody waits for (schedules, triggers and background API calls) or Every
run. A reviewer model then checks each answer against what the agent did,
and the agent fixes it once when the reviewer finds a problem; only the
final answer is delivered. A run someone waits for takes longer by one or
two model calls, and the review is paid from the same budgets as the run.
If the reviewer fails or runs out of time, the answer is delivered
unreviewed. The same setting is `agnes agent update <slug> --run-review
background` (`off`, `background` or `always`), and `run_review` in the
agent API.

The agent's run history marks the runs whose review changed something or
did not run: revised after review, revised but flagged again, sent back by
review (the revision could not finish, so the first answer was delivered),
or the review failed or was skipped. A run whose answer the reviewer
approved carries no mark. Open a run to see the review's outcome, the
reviewer model, what the review cost (it is part of the run's cost) and how
long it took. `agnes agent runs <slug>` marks every reviewed run
(`[review: approved]`, `[review: revised]` and so on), and `agnes agent run
show <slug> <run-id>` prints the review on its `review:` line. The
reviewer's reasons are not shown there.

## For technical users: CLI and API

These commands use the {{ brand }} CLI (see
[The {{ brand }} CLI and Claude Code](/documentation/cli-and-claude-code)).

```bash
agnes agent list                          # your agents and ones shared with you
agnes agent show <slug>                   # full configuration
agnes agent create "Research" --description "Research assistant" --status draft
agnes agent update <slug> --name "Research" --role "Analyst" --tone "Concise"
agnes agent update <slug> --prompt-file prompt.txt --status ready
agnes agent update <slug> --clear-model --clear-budget
agnes chat <slug>                         # interactive terminal chat with the agent
agnes chat <slug> --once "Summarise last week's churn"   # one prompt, then exit
agnes chat --session <id> --once "And for last month?"   # one more message to an existing conversation
printf 'Line one\nLine two' | agnes chat --session <id>   # piped input is sent as one message
agnes chat --session <id> --jsonl         # machine mode for scripts: JSON lines on stdin and stdout
agnes agent ask <slug> "Top 5 accounts by MRR?"          # one-shot answer
agnes agent memory list <slug>            # review the agent's notebook
agnes agent memory approve <slug> <memory-id>
agnes agent memory archive <slug> <memory-id>
agnes agent memory suggest <slug> <memory-id>   # suggest a pending note to everyone, for a reviewer to decide
agnes agent memory share <slug> <memory-id>     # let everyone who runs the agent use this note
agnes agent memory unshare <slug> <memory-id>
agnes agent schedule list [<slug>]        # every schedule you own when no slug is given
agnes agent schedule edit <slug> <name> --prompt "…"
agnes agent schedule edit <slug> <name> --timezone Europe/Prague   # or --clear-timezone for UTC
agnes agent schedule run <slug> <name>    # Run now
agnes agent runs <slug>                   # recent runs, their status and a link to each conversation
agnes agent run show <slug> <run-id>      # one run: status, prompt, summary
agnes agent run show <slug> <run-id> --transcript   # what the run said and did, with purchases
agnes agent ask <slug> "…" --background   # start a long run, print job and run ids, exit
agnes agent job <job-id> --wait           # fetch a background run's answer
```

**Reading what a run did.** `agnes agent run show <slug> <run-id>
--transcript` prints the run's messages in order, every tool it called with the
result it got, and the purchases it made (amount, merchant, state and any
refusal reason); add `--json` for the raw record. You can read it for a run you
started yourself, for a run of your own agent that ran as you (one you started,
or a schedule or webhook run), and as an admin for any run. A run someone else
started on your agent ran with their access, so it is theirs to read, not
yours. Values of request and response headers that look like credentials —
sign-in tokens, cookies, API keys, payment signatures — are hidden; nothing
else is, so a secret written into an argument or a result stays visible. Very
long texts and results are shortened and say how long they were. For a run
recorded before this existed, the transcript may say it cannot tell which
messages belonged to the run, and then shows none. The MCP tool is
`agent_run_transcript`.

For an agent shared with you, use its id (shown in `agnes agent list`) instead
of the slug: a slug is only unique among its owner's agents. If a slug matches
more than one agent you can use, the CLI lists them with owner and id and asks
you to pass the id.

**Long runs.** Every `agnes agent ask` sends an idempotency key and prints it. If the
connection drops before you see an answer, rerun the same prompt with
`--idempotency-key <key>` and no second run starts. The job and run ids are printed as
soon as the server accepts the run. `agnes agent job <job-id> --wait` stops waiting after
`--timeout` seconds, but the run itself keeps going.

**When `agnes chat --once` loses the connection.** `agnes chat <slug> --once` and piped
input to `agnes chat <slug>` open a conversation for one message and close it when the
answer arrives. If the connection drops or the stream stops before the CLI can confirm
the turn finished, the conversation is kept instead, because the agent may still be
working on it. The error names the session: read what it saved with
`agnes chat transcript <id>` before you send the prompt again, so an action the agent
already took is not repeated.

`agnes chat --session <id> --once "<prompt>"` sends one message to a conversation you
already have and exits with the answer. It never opens a new conversation and never
closes the existing one, whatever happens. If the agent is still working on an earlier
message in that conversation, the command says so and exits without sending.
An empty or blank `--once` message is refused before anything is opened or sent, so it
never leaves an empty conversation behind.
Resuming a conversation interactively with `agnes chat --session <id>` prints its web link under the banner.

**When an agent cannot be found.** If `agnes chat <slug>` or `agnes agent ask <slug>`
answers `agent_not_found`, the agent may not exist, or you may not have access to it.
If it answers `chat_access_denied`, your account cannot use chat, so no agent can be
started for you. In either case, if you expected it to work, ask your admin to check
your access.

**Runs that wait too long are not started.** A background run, a scheduled run or a
triggered run waits in a queue until the server has room for it. If it is still waiting
15 minutes after it was accepted (an admin can change this in Instance settings), it
is not started at all: no prompt is sent, and no conversation is created (if the time
runs out while its conversation is being opened, that conversation stays empty). The run is
recorded as failed with the code `start_deadline_passed` and the message says how long
it waited. Run it again if you still need it.

**Why a run ended.** `agnes agent run show <slug> <run-id>` has an `ended:` line and a
`compactions:` line. `completed` means the engine finished its turn normally, or the run
handed back its task's result; it says nothing about whether the task succeeded, which
the run's status and summary tell you. A task run that asked a question reads
`waiting_for_input`, and keeps that after the question is answered.
`background_wait` means the agent ended its turn while work it started in the background
was still running, so the answer may be early. `context_exhausted` means the
conversation outgrew the model's context: split the task into smaller runs.
`max_turns`, `budget_exhausted` and `timed_out` mean a limit stopped the run. `unknown`
means the engine gave no clear sign of a normal ending, for example the connection
dropped; read the conversation before relying on the result. `compactions` counts how
often the engine had to compress the conversation to keep going: `0` means none, a number
marked `at least` means the run ended before the count was complete, and `unknown` means
the run was recorded before this existed. A turn the engine paused because it was using
an unusually large amount of AI shows `budget_exhausted`; continue it to resume.

`list`, `show`, `ask` and `chat` work with your normal CLI login.
Changing settings with `agnes agent update` needs a full-surface personal
token loaded with `agnes auth import-token` (or an interactive sign-in). That
includes the scope modes (`--plugins-mode`, `--tables-mode` and the rest),
within the same limits the [Agents](/agents) page applies. Reading memories
also needs a full-surface token. Creating or deleting an agent, replacing its
scope grants with `agnes agent scope set`, approving or archiving memories, and
issuing tokens need an interactive sign-in: the server refuses those for a
personal access token. If one of these answers with a 403, that is why; make the change at
[Agents](/agents) where you can, or ask your admin.

**Scheduled structured output.** A schedule can be given a JSON Schema to check and store
each run's answer against (`response_format`, set through the API — there is no UI or CLI
control for it yet), so a later run — or you, via `agnes agent runs <slug>` — can read back
what a previous one found. Unlike a direct API call below, which asks for JSON only, a
scheduled run still writes its answer like an ordinary chat message, prose and all, ending
with the JSON in a ```json block: the run's conversation stays readable, and only the JSON
is checked and stored. See [API documentation](/documentation/api) for the schema contract.

**Calling an agent as an API.** An automation (a cron job, a workflow tool,
another system) can call an agent with
`POST {{ server_url }}/api/v1/agents/<slug>/responses` and a Bearer token.
`agnes agent token <slug> --name <label>` issues an agent token that can act
only as that agent. The label is plain text of at most 200 characters: line
breaks, tabs and invisible formatting characters are refused. Tokens can be issued only for an agent whose scope is
fully selected — never for the default agent or one that mirrors your whole
stack — and the token is shown once. The full reference is at
[API documentation](/documentation/api).

The call waits up to `timeout_s` seconds for the answer. If the agent is still
working by then, the response is `202` with a `job_id` (and usually a `run_id`)
instead of the answer. The run keeps going: do not resend the prompt, fetch the
answer later with `GET {{ server_url }}/api/v1/jobs/<job_id>` and the same token.
This also happens when the answer was still being written at the deadline, so
you never get part of an answer. Send `"background": true` to get the `202` at
once.

If {{ brand }} cannot record the run, the call answers `503` with
`run_record_unavailable` and nothing runs; retry it.

If the agent's conversation is deleted while the call is waiting, the call
answers `409` with `session_purged` and whatever the agent had answered so far
as `partial_answer`. A background job ends `failed` with the same code. A
partial answer is not a finished one, and the deleted conversation is not
resumed.

**Stopping a run.** When your administrator has turned run cancelling on, you
can stop a run you started, a run of your own agent that runs with your
permissions, or (as an Admin) any run: `agnes agent run cancel <run_id>`, or
`POST {{ server_url }}/api/v1/agent-runs/<run_id>/cancel`. A run that had not
started yet stops at once (`stopped`). A run that was already working answers
`requested`: the stop was sent, and the run counts as stopped only once that is
confirmed. Its further purchases are refused straight away. On some engines a
stop can stay `requested` for good, because the engine cannot confirm it.
The answer also lists what the run bought: paid, signed but not yet settled,
reserved, and refused. A caller waiting on the run gets `409` with
`run_cancelled` and the answer so far.

On the [Agents](/agents) page, open your agent and its **Runs** section: a run
you may stop has a **Cancel run** button while it is queued or running. A run
that has already ended has none; stop it from the CLI or the API if you need
to. After you confirm, the run's row says
what happened — stopped, stop requested, already finished, or already stopped —
and lists what the run bought. Amounts appear only if you funded those
purchases or are an Admin; otherwise you see how many there were. A run whose
stop is not confirmed yet is marked **stop requested**.

The run's model cost can still be partial after it stops. **Recorded so far
(partial)** shows only the usage already measured; it can update when a model
call's final usage arrives. **Cost unavailable** means no cost has been
measured yet. These figures are estimates, not invoices.

**Limits a script runs into.** Every run opens a conversation, and conversations
are limited per person, across every surface — see
[If you hit your conversation limit](/documentation/chats#if-you-hit-your-conversation-limit).
A start the limit refuses answers `429` with `code: concurrency_cap`, `open`, `cap`
and the ids of the conversations holding the slots (`agnes agent ask` and `agnes
chat` print the same); `agnes status` and `GET /api/me` show the count before you
start. A message sent too soon after the previous one ends the turn with a
`RUN_ERROR` whose code is `rate_limited` and whose `retry_after_seconds` says how
long to wait. Neither refusal is a lost message — the conversation is unchanged.

**Fetching a run's generated files.** A one-shot run (`agent_ask` /
`POST /responses`) that writes a file — a report, a spreadsheet, a generated
deck — hands you its files two ways, depending on how the answer came back.
A normal answer carries a `session_id`: list its files with the
`agent_session_files` tool and fetch one with `agent_session_file_download`
(`agent_ask` also lists the files it produced right in its result, and keeps
the `session_id` and the answer even when the run fails after its turn, for
example on a schema mismatch). A run that outlasted the wait and became a
background job carries a `job_id` instead: use `agent_job_files` and
`agent_job_file_download`; the job also reports its `session_id` as soon as it
has one. A scheduled or triggered run keeps its `session_id` on the run itself
(`agent_runs`, `agent_run_get`). Files written by an agent your agent handed a
request to appear in the same listing, marked with their own session id:
fetch those with that id. A small file (under 256 KB) comes back inline in
the tool's response; a larger one comes back as a signed `download_url` you
can open in a browser with no sign-in, valid for ten minutes by default (an
admin can change this with `agent_runtime.file_link_ttl_s` in Instance settings).
A link needs the instance's public URL (`server.public_url` in Instance
settings); an opened link that has expired shows a short "link expired" page.
A file larger than `chat.agent_api_artifact_max_bytes` (25 MB by default) is
not kept once the run's sandbox ends. The same from a terminal:
`agnes agent ask` prints the session id and the produced files on stderr after
the answer, `agnes agent files <session_id>`,
`agnes agent file <session_id> <path> --out <file>` (streamed to disk; it
refuses to replace an existing file unless you add `--force`, and `--out -`
streams the bytes to stdout so you can pipe them), and
`--link` to print the signed link instead of downloading (add `--job` when you
have a job id). In Slack, a direct-message reply that produced files is
followed by a message with a signed link per file (up to ten); a channel
thread only says how many files exist and points to the web chat. REST:
`GET /api/v1/sessions/<session_id>/files`, `.../files/download` and
`POST .../files/link` (only a file under `outputs/` can be linked), or the
`/api/v1/jobs/<job_id>/files` equivalents.

**In Claude Desktop, step by step.** After the agent answers, ask Claude to
fetch the files the agent produced. It lists them with `agent_session_files`
and downloads a small one itself. For a larger file it hands you a link: open
it in your browser within the validity period, or ask Claude for a fresh one.
Whoever holds a link can open that file until it expires, so do not paste it
where others should not read it. A link stops working when the person who made
it is deactivated, loses access to chat, or has their sessions ended: when they
choose **Sign out**, change or reset their password, or an admin revokes their
sessions (`POST /api/admin/users/{user_id}/revoke-sessions`). Ending sessions
ends links only on an instance that keeps its application state in Postgres.
A link made with a personal access token also stops working once that token is
revoked or expires, and a link made through a
[connector](/documentation/connect-your-tools) that signed in with OAuth (for
example Claude Desktop or Claude.ai) once that connector revokes its token. A
Cowork setup bundle signs in with a personal access token, so its links follow
the personal access token rule. The list in `agent_ask`'s result
leaves out uploaded files and helper scripts, and `agnes agent ask` leaves out
uploaded files; `agent_session_files` and `agnes agent files` list everything.

### Extra egress hosts

`agnes agent profile set <slug> --egress-host <host>` asks for an extra network
host a workflow step of the agent may reach (DNS names, no IP addresses). The agent's chat takes its network
policy from the instance, so an extra host does not reach it. Two different things are involved: your request, and the instance
ceiling `agents.execution.allowed_egress_hosts`, which the operator sets in
`instance.yaml`. It is not editable in [Instance settings](/admin/server-config)
today. A request outside the ceiling is refused, and the message tells you
whether the ceiling is empty (no extra host is allowed at all) or lists what it
allows. `agnes agent profile show <slug>` prints the ceiling and where it comes
from; ask your operator to widen it. If the operator's list contains an entry
that can never match (an IP address, or a DNS name spelling one), `show` prints
a warning; the entry is still kept.

## Limiting an agent to specific tools (action policy)

An agent can be limited to exactly the tools it needs and to fixed values for
arguments like a destination channel. Report actions do not need a policy: they
open an ordinary chat with the agent. A saved policy limits the agent's connection
tools to the listed ones everywhere (chats, schedules and report actions), not
only in report actions, so any other connection tool it can reach today stops
being available; built-in tools are not affected. The builder names the tools
that read data you would lose before you save, and the command line lists them
after saving.
Only the agent's owner or an admin sets this:

```bash
agnes agent action-policy <slug>                                   # show the policy
agnes agent action-policy <slug> --tool <tool_id> --fixed <tool_id>:channel_id=C123
agnes agent action-policy <slug> --tool <tool_id> --allowed <tool_id>:team=a,b
agnes agent action-policy <slug> --clear                           # remove it
```

Numbers and `true`/`false` keep their type; anything else is text. Argument
names must be ones the tool publishes. A tool or argument value outside the
policy is not offered and is refused when the agent tries it. An action runs
with the account of the person who started it, so that person has to have
connected the service under Settings › Connections first; you are asked to connect or
reconnect it if not. This needs the Postgres backend.

## Sharing Rules

Sharing Rules are what you allow your agents to share when another person's agent sends them a message. Nobody's agent can message yours until you allow it. Tell your assistant in a chat, for example: "Answer other people's agents for me. You may share when I am free and what I eat. Never share anything about salaries or hiring." It keeps three things:

- **Who may ask**: everyone on this instance, or only the people you name.
- **Your Sharing Rules**: what it may share and what never, in your own words.
- **Which of your other agents it may consult**, for example your executive assistant for your calendar. When you name none, it may consult any of your agents.

Another agent's message reaches yours as described in [Agents messaging other agents](/documentation/messaging-agents). Say "stop answering other agents" to switch it off. From the command line, `agnes agent exchange rules show|set|off` manages the same settings, and `agnes agent exchange colleagues <name>` finds a colleague and says whether their agent takes messages. With the API it is `GET`, `PUT` and `DELETE /api/v1/me/agent-exchange-policy`.

## Tips

- One agent, one job. Two narrow agents beat one that does everything.
- Name it last, once you know what it is for — the address is fixed when
  you mark it ready.
- Re-test in Preview after you change instructions or scope.
- Test a new schedule with **Run now** before you rely on it.
- If a schedule keeps asking the same question, answer it in the prompt.


## Message size

Agent session messages and one-shot response inputs share the chat message limit: 100,000 characters by default. Longer inputs return a validation error (`message_too_long`). Admins can change `chat.max_message_chars` in [Instance settings](/admin/server-config) without a restart. When requesting structured output, leave room for the schema instructions appended to the input. Upload long documents instead of pasting them into a message.
