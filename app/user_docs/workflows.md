---
title: Workflows
summary: Write a process as a workflow, check it before it can run, and read the workflows you can open.
section: Building with Agnes
order: 40
requires: agent_workflows
---

## What a workflow is

A workflow is a process written down as text: a goal, what starts it, the
agents, people and channels it uses, and the steps it takes. {{ brand }} checks
it before it can run, so a missing agent, a message aimed at the wrong channel
or a loop without an end shows up while you write, not when it matters.

A workflow is a kind of [Artifact](/artifacts). It has versions, sharing and
comments like any other. Agents decide freely inside a step; the shape of the
process and everything it may do outside {{ brand }} are written in it.

This release lets you write, check, save and read workflows. Saving a version
does not run anything: turning a version on and running it come in later
releases.

## Write one

You rarely write it by hand. Ask your agent to turn a repeating process into a
workflow; it reads the language with the `workflow_dsl` tool, drafts the
definition, checks it with `workflow_validate` and saves it with
`workflow_create`. You review the result.

A small example, checking a project every three hours and posting a problem once:

```yaml
workflow: support-watch
goal: Every real problem raised in the Support Desk reaches #support-alerts
trigger: {schedule: "every 3h"}
bindings:
  reviewer: {agent: support-reviewer}
  channel: {slack_channel: "#support-alerts"}
  project: {linear_project: "Support Desk"}
do:
  - read:
      agent: $bindings.reviewer
      tools: [linear.read_comments]
      input: {project: $bindings.project, since: $run.previous_success}
      output_schema: {comments: [{id: string, text: string}]}
  - notify:
      call: slack.post_message
      input: {channel: $bindings.channel, text: $read.output}
      approval: none
```

The rules that matter most:

- A step that writes outside {{ brand }} (a Slack message, a Linear comment)
  must say how it is approved: `none`, `agent` or `person`.
- Where a message goes is always fixed in the workflow or taken from a binding.
  It is never decided by an agent's answer.
- An agent step may only read. Writing goes through a `call` step.
- Loops need a limit, and a workflow may contain at most three levels of other
  workflows, never itself.

## Check, save, read

From the command line:

```bash
agnes workflow validate support-watch.yaml
agnes workflow create support-watch.yaml
agnes workflow list
agnes workflow show <workflow>
agnes workflow update <workflow> support-watch.yaml --base-version 1
```

`validate` lists every problem with a code and the place it is in; nothing is
saved. `create` and `update` check the same way and refuse a definition with
problems. `update` needs the version you started from: if someone saved a newer
one in the meantime, you are told and nothing is overwritten. `show` prints the
definition of the latest version, or of the one you ask for with `--version`.

The same actions are in the `workflow_*` tools of the MCP server and in the
`/api/workflows` API.

## Who can do what

Anyone signed in can write a workflow and becomes its owner. Sharing follows
Artifacts: a Reader can open it, an Editor can save new versions, and only the
owner and admins manage it. If a workflow is moved to a new owner, or put in the
bin, it is paused; restoring it from the bin does not turn it back on.

An admin turns Workflows on in the server settings. Until then these commands
and tools say workflows are not turned on.

## Approvals

A step that writes outside {{ brand }} says how it is approved. `none` asks nobody; the checks on the
destination and the content still run. `agent($bindings.reviewer)` has the named agent read the exact action
and answer allow or deny with a reason; the agent has no tools and treats the message text as untrusted. A
denial stops that action and tells the workflow's owner. `person` waits for a person: the named one, or the
owner or an active deputy.

```bash
agnes workflow approvals
```

lists what is waiting for you. Approving or rejecting is done in the web app, by you in your own signed-in
session; the command line, your agent and tokens can only list. You approve exactly the content you were shown:
if it changes, the approval no longer matches and you are asked again. An approval that is not answered in
72 hours expires and never approves.
