---
title: Tasks an agent keeps for you
summary: Let an agent that works on its own keep one task per customer or case, deliver each result into its own topic, and retry or cancel the work from the list.
section: Building with Agnes
order: 15
requires: autonomous_agent
---

## What a task is

An agent that works on its own, for example on a schedule, can keep a **task** for each thing it looks after: a customer, a case, a ticket. A task belongs to one subject, which the agent identifies by a stable id from your data, and it has one topic of yours where its results appear. The next time the agent works on the same subject it continues in the same topic, and it reopens that topic if you marked it done.

Only one task of an agent runs at a time. When the agent finds several subjects in one run, the first one is worked on in that run and the others wait in the queue; each starts in its own run. A task can be:

- **queued**, waiting for its turn or for the retry delay;
- **running**, being worked on;
- **done**, with the result posted in its topic;
- **failed**, with a note in its topic and an item in your inbox;
- **cancelled**.

## What you receive

When a task is done the agent posts its result into the task's topic. A result always lists its sources, so you can check where the facts come from. If your administrator has set up Slack and you linked your account, you also get one Slack message with the topic title and a link; the result itself stays in Agnes.

If a run ends without delivering, the task is tried again after a delay, and after the allowed number of attempts it is marked failed and you are told. If it is not known whether a run did its work, the task is not tried again on its own: it is marked failed and you decide whether to retry it.

## Pausing, cancelling and closing

- **Pausing the agent** stops its running tasks without counting a failure; they start again from the beginning once you resume the agent. See [Pausing an agent](/documentation/pausing-an-agent).
- **Cancelling a task** stops the run working on it and the task is never retried.
- **Marking the task's topic done** cancels the task, the same way.

## From the command line

```
agnes agent task list <agent> [--state failed] [--json]
agnes agent task cancel <task-id>
agnes agent task retry <task-id>
```

`<agent>` is the agent's slug or id. Retrying works on a failed task only: it goes back to the queue with its failures reset and starts within a minute or so. You use your own sign-in or personal access token; an agent cannot cancel or retry its own tasks.

## Limits your administrator sets

Open **Server configuration** to change how many attempts a task gets and how long it waits between attempts. Tasks are available while the **Let agents work on their own** setting is on. Turning it off stops new tasks from starting, but you can still list and cancel the ones that exist.
