---
title: Tasks an agent keeps for you
summary: Let an agent that works on its own keep one task per customer or case, let it ask a colleague when it is stuck, deliver each result into its own topic, and retry or cancel the work from the list.
section: Building with {{ brand }}
order: 15
requires: autonomous_agent
---

## What a task is

An agent that works on its own, for example on a schedule, can keep a **task** for each thing it looks after: a customer, a case, a ticket. A task belongs to one subject, which the agent identifies by a stable id from your data, and it has one topic of yours where its results appear. The next time the agent works on the same subject it continues in the same topic, and it reopens that topic if you marked it done.

Only one task of an agent runs at a time. When the agent finds several subjects in one run, the first one is worked on in that run and the others wait in the queue; each starts in its own run. A task can be:

- **queued**, waiting for its turn or for the retry delay;
- **running**, being worked on;
- **waiting for an answer**, after the agent asked a colleague (see below);
- **done**, with the result posted in its topic;
- **failed**, with a note in its topic and an item in your inbox;
- **cancelled**.

## What you receive

When a task is done the agent posts its result into the task's topic. A result always lists its sources, so you can check where the facts come from. If your administrator has set up Slack and you linked your account, you also get one Slack message with the topic title and a link; the result itself stays in {{ brand }}.

If a run ends without delivering, the task is tried again after a delay, and after the allowed number of attempts it is marked failed and you are told. If it is not known whether a run did its work, the task is not tried again on its own: it is marked failed and you decide whether to retry it.

## When the agent needs a person

An agent can ask you, its owner, or a colleague instead of guessing. It may always ask you; you decide which colleagues it may ask: you add people as the agent's **contacts**. A contact must be able to run the agent, and adding one records your agreement that the agent may share what it worked on with that person. They see each question and what the agent says it already tried, and nothing else from your data, so check who you add.

When the agent asks, its task waits and the agent stops working: nothing runs while it waits. The colleague sees the question as a card with an **Answer** button in their conversation with the agent, gets an item in their inbox and, if Slack is set up and they linked it, a Slack message with a link. You see a copy of the question in the task's topic.

- When they answer, the task starts again in a new run that receives the answer, and you see the answer in the topic.
- If they have not answered after one working day they get one reminder. Working days are Monday to Friday in their time zone; holidays are not counted.
- After three working days the question expires: you are told in your inbox and the topic, and the task continues without the answer, so the agent may deliver what it can. A colleague who answers later is not ignored: the answer is kept and shown to you, but the task is not started again.
- Only the person asked can answer, and only the first answer counts.
- When the People section is on and the agent asked you, its owner, the question is not left waiting for you alone. After the handover time (4 working hours unless an admin changed it) it is handed to the agent's backup, and after the same time again up your manager line, until someone answers or the question expires. Each person who receives it gets the question in their chat and in their inbox with the reason ("You are ... backup for ...; ... did not answer for 4 working hours"), and everyone it was handed to may answer; the first answer counts and the others see the question as answered. The topic shows who it was handed to and who answered.
- While you have paused the agent the clock stops and resumes with the time that was left; an answer given during a pause is used after you resume the agent.

## Answering an agent's question

If an agent asked you something, you find the question in your conversation with that agent and in your inbox. Press **Answer**, write your reply and send it. Your reply is shared with the person who owns the agent. If the question reached you because the person it was first asked did not answer, the card and the inbox item say why. The handed-over card appears in your conversation with the agent when you may run it, otherwise in your home conversation with {{ brand }} when you have one. From the command line you can use `agnes agent question answer <question-id> "<your answer>"`, with your own sign-in or personal access token.

## Pausing, cancelling and closing

- **Pausing the agent** stops its running tasks without counting a failure; they start again from the beginning once you resume the agent. See [Pausing an agent](/documentation/pausing-an-agent).
- **Cancelling a task** stops the run working on it and the task is never retried. A question it was waiting on is withdrawn.
- **Marking the task's topic done** cancels the task, the same way.

## From the command line

```
agnes agent task list <agent> [--state failed] [--json]
agnes agent task cancel <task-id>
agnes agent task retry <task-id>
agnes agent contact list <agent>
agnes agent contact add <agent> <email>
agnes agent contact remove <agent> <email>
```

`<agent>` is the agent's slug or id. Retrying works on a failed task only: it goes back to the queue with its failures reset and starts within a minute or so. You use your own sign-in or personal access token; an agent cannot cancel or retry its own tasks.

## Limits your administrator sets

Open **Server configuration** to change how many attempts a task gets, how long it waits between attempts, how many working days pass before a question is reminded and before it expires (and, in People settings, how many working hours before an unanswered question to an owner is handed over), and how many questions an agent may ask about one task. Tasks are available while the **Let agents work on their own** setting is on. Turning it off stops new tasks from starting, but you can still list and cancel the ones that exist.
