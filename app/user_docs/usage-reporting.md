---
title: Usage reporting
summary: What {{ brand }} records about how it is used, what it sends to the receiver your administrators chose, and what never leaves the instance.
section: Help and privacy
order: 12
requires: product_events
---

Your administrators have turned on usage reporting. {{ brand }} keeps a short
record of what people and agents do on this instance and, once your
administrators have set a destination, sends it there in batches, so they can
see how {{ brand }} is used: how many people are active in a week, which
features they reach for, and where things fail. This page says exactly what is
in that record. For everything else {{ brand }} keeps about your work, see
[Privacy and your data](/documentation/privacy-and-your-data).

## What a product event is

A product event is one line of metadata about one thing someone did: what
happened, when, who (as a hashed id and an e-mail domain), which client it came
through, which object it touched, how long it took and whether it worked.

It is never the content. A product event does not hold a prompt, an answer, a
message, a title, a comment, a query, a file name or a document. An event for a
chat message records that a message was sent and how many characters it had, not
what it said.

Every event also carries the name this instance reports itself under, so the
receiver can tell instances apart.

## What is recorded

**People and accounts**

- An account is created, invited, activated or deactivated, and whether an admin
  or a sign-in did it.

**Chat**

- You send a message in chat: which surface it came from (web, Slack, Teams, the
  API, MCP) and its length.
- An answer ends: whether it completed, failed, was cancelled or ran out of
  budget, how long it took, how long until the first words appeared, how many
  tokens went in and out, and the model. A question that never gets an answer is
  recorded as not answered after 30 minutes.
- You rate an answer up or down.

**Artifacts**

- An artifact is created, or a new version of it is saved.
- An artifact is opened, by a signed-in reader or by an anonymous one.
- An artifact is shared, and how: with groups, with people, with a public link or
  with a password link, with the number of groups and people.
- A comment or a reply is added.
- An artifact's data is refreshed, and whether the refresh worked.

**Agents**

- An agent run ends: which agent, how it ended, how long it took, the tokens it
  used and what they cost.
- A proposal is approved or rejected, either an agent-builder change or a note
  in an agent's memory.

**Tools**

- An MCP tool is called: the tool's name, how long it took, whether it worked and
  which client made the call. The arguments are never recorded, only a
  fingerprint of them, so repeated calls can be recognized. When an agent
  makes the call for a person, the person is recorded as a hashed id. A call
  made while {{ brand }} chat is answering carries the id of that answer, so a
  tool call can be matched to the answer it was part of.

**Home**

- You open Home, and which layout it shows. Opening it again within the same
  quarter of an hour (for example 10:00 to 10:15) counts once.
- You open a number or a Waiting on you item from Home, and its kind from a
  fixed list (for example a metric, a check, an approval or a finding). Its
  title and value are never recorded.
- You pin a number to Home or unpin it, and which metric or artifact it is.

Administrators see these counted on the [Adoption](/admin/adoption) page under
**Home**: how many people opened Home, how many of them opened something from
it, what they opened and how many numbers were pinned or unpinned, and for each
person the days they opened Home and how many items they opened from it. The
page names people the same way its other tables do. Opening an item counts;
approving or answering it right on Home is not counted separately.

**Data access**

- A table refused to you on a query, a catalog read, a snapshot or a data
  download is recorded: why (the table is in no data package, its package is not granted to you, it is in
  a package you can add, it is an internal table, it was retired, an agent's
  scope does not include it, or the name matches no table), which next step was
  offered, how many packages
  you could add, and the table's id when the table is registered. A name that
  matches no table is never recorded, so what you typed does not leave the
  instance. The answer you get does not change.

**Coding-agent sessions**

- A Claude Code or Codex session that reached {{ brand }} (see
  [Sending your Claude Code and Codex sessions](/documentation/session-telemetry))
  is recorded once, with its number of turns, tool calls and tool errors, the
  model and the tokens. The transcript is not part of the event.

### Counting active people

A person is counted as active in a week when {{ brand }} recorded at least one
of these for them: an answer in chat, an artifact created or edited, an agent
run they started that finished without error, a coding-agent session with at
least one turn, or an MCP tool call the server itself saw. A schedule, a script,
a service account or an agent acting on its own never makes anyone active.

## What never leaves the instance

- **No content.** Prompts, answers, messages, titles, comments, queries, file
  names and documents are not in any event. The set of details an event may carry
  is fixed, and anything outside it is dropped before it is stored.
- **No e-mail addresses and no user ids.** A person appears as a short hash of
  their e-mail address, the same on every instance, together with the domain of
  that address. A hash is not anonymous to someone who already has your address,
  because they can compute the same one; it keeps the address itself out of the
  record.
- **No reach beyond the receiver.** Events go only to the address your
  administrators entered, over HTTPS, and nowhere else. When no address is
  entered and the ops export is on, they go to the table `agnes_event` in its
  Storage bucket instead, unless administrators turned that off (see
  [Ops export](/documentation/ops-export)). See
  [Privacy and your data](/documentation/privacy-and-your-data).

Your administrators can go further. With `include_person` switched off, no
person id, no e-mail domain and no person named inside an account or tool event
leave the instance: the batches and the export carry events without anyone
attached, which still counts how much happens but no longer who did it. The
instance's own table still holds the ids for its own counts.

Events stay on the instance for a retention window (90 days by default) and are
then deleted, whether or not they were sent.

## Where an admin sees the status

Reporting is a switch and a set of settings under `product_events` in
[Instance settings](/admin/server-config): the receiver address, the name the
instance reports under, an optional account label, `include_person`, the batch
size, how often batches are sent and how long events are kept. The receiver's
header and any secret path segment are stored encrypted and set with the
commands below, never typed into the settings.

```bash
agnes admin product-events status
agnes admin product-events send-test
```

- `status` shows whether reporting is on, the receiver's host, how many events
  are waiting, when the last batch was sent and when it last failed, whether
  delivery is paused, and how many events of each kind were recorded in the
  last day. It says `stalled` when events are piling up because no worker is
  sending them or no instance name is set.
- `send-test` posts one synthetic event to the receiver and reports the answer,
  so a new address or header can be checked before reporting is relied on. It
  works while reporting is off and stores nothing.
- `export` writes the recorded events as NDJSON or CSV, with `include_person`
  applied, for a warehouse that pulls them itself.
- `backfill --since <date>` rebuilds events from history that predates the day
  reporting was turned on. Running it again adds nothing.
- `auth-header` and `endpoint-secret` set, clear or check the two stored
  secrets.

Product events need the Postgres app-state backend. On an instance that does not
run it, turning reporting on records nothing.

## Reporting from your own computer

When you use {{ brand }}'s tools from an AI client through the local MCP bridge
(`agnes mcp`), the bridge reports each tool call it handled to your instance: the
tool's name, how long it took, whether it worked, and the name and version of the
AI client that called it. The report carries neither the arguments nor the
result of the call.

These reports are marked as reported by the client. They are counted as usage,
but they never make anyone an active person, because a client can say
anything; only calls the server saw itself do.

If the instance has reporting off, the bridge's reports are discarded.
