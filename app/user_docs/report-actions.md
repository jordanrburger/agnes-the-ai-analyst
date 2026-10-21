---
title: "Report actions: define your own action"
summary: Let a report do one thing in your own tools, such as filing a task in a tracker or posting to a chat channel, with a reader approving every run.
section: Building with Agnes
order: 35
requires: agent_profiles
audience: admin
---

## What it is

A **report action** is a button in a published report that does one thing in
a connected system, for example files a task in your tracker or posts a
message in a chat channel. Nothing happens on its own: the reader prepares
the action, sees the exact task and the numbers it is built from, and
approves it. The agent then makes one write and the result is recorded.

You define what an action can do. Which system it talks to, which tools it
may call and which values it may use are decided by an **action policy** on
an agent. This page walks through the whole setup, from connecting a system
to what a reader sees.

## Before you start

- An administrator has turned on **Report actions** in server settings. While
  it is off, declaring actions and every action page answer that the feature
  is disabled, and an action policy you save has no effect yet.
- The instance runs on the Postgres app-state backend. On any other backend
  the action policy cannot be saved.
- The system you want to act in has an MCP server, and each person who will
  approve an action can sign in to it with their own account. An action
  always runs with the approving reader's own sign-in, never with yours and
  never with a shared one.

## Step 1: Connect the system

An administrator registers the MCP server on
[MCP sources](/admin/mcp-sources) and allows the groups that may use its
tools. Choose a sign-in where each person uses their own login. Tools that
change data also need the administrator to allow writes for those groups.

## Step 2: Create the agent that acts

Open [Agents](/agents) and create an agent that exists only to run this
action. Give it narrow instructions, for example "File one task from the
details you are given, then stop." Under **Capabilities**, attach the
connection from step 1 so the agent can reach its tools. Share the agent
with the people who will run the report's action.

## Step 3: Set its action policy

Open the agent and expand **Action policy**. It lists every tool the agent can
reach through its connections.

1. Tick the tools the action may call. Tools of a connection that uses one shared login cannot be ticked, because an action always signs in as the reader. An action can call nothing else. Keep
   the list as short as the job allows, ideally one tool.
2. For each argument the tool takes, choose how far the agent may decide:
   - **Anything the agent decides**: no limit.
   - **Always this value**: the argument is fixed. Use it for things that must
     never vary, such as the project or channel.
   - **One of these values**: the agent may choose among the values you list.

   The form offers the right field for each argument: text, number, yes or
   no, or a list when the tool offers fixed choices. Arguments that hold
   nested or list values cannot be limited here, and the form says so.
3. Select **Save action policy**. A message under the button lists anything
   the server could not check, for example a tool that publishes no argument
   list.

The server checks the values again when you save and refuses a value of the
wrong type, such as text where a number is expected. Limits the form cannot
show, for example ones set from the command line, are kept as they are.

From the command line, `agnes agent action-policy <slug> --list-tools` lists
the tools and their arguments, and `--tool`, `--fixed`, `--allowed` and
`--clear` change the policy.

## Step 4: Declare the action in a report

When you publish a report version, declare the action: its label, the agent
from step 2, and the task, written in your words with placeholders for the
numbers from the report's queries. See [Artifacts](/documentation/artifacts),
section *Actions in a report*.

## What the reader sees

1. **Prepare.** The reader selects the action. The page shows the exact task
   with the reader's own numbers filled in, how many rows each input has, and
   when they were computed.
2. **Confirm.** The reader confirms in a signed-in browser session. A token or
   another agent cannot do this for them.
3. **Run.** The agent starts with only the tools in its action policy and makes
   one write with the reader's own sign-in. If the reader has not signed in to
   the system yet, they are asked to connect first.
4. **Outcome.** The run ends as succeeded, failed or unknown. Unknown means
   the outcome could not be confirmed, and {{ brand }} never retries on its
   own, so check the target system before running it again.

## Tips

- One tool, fixed values for everything that must not vary, and a task that
  names exactly what to write. The smaller the policy, the easier it is for a
  reader to approve with confidence.
- Test the action yourself on a draft report before sharing it.
- If you change the agent's instructions or its policy after publishing a
  version, republish the report so its actions use the new setup.
