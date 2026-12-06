---
title: Pausing an agent
summary: Pause an agent you own to stop everything it would start on its own, and resume it when you are ready.
section: Building with {{ brand }}
order: 14
requires: autonomous_agent
---

## What pausing does

An agent can work without you: on a schedule, from a trigger or webhook, or in a conversation someone shares with it. **Pausing** is the owner's brake. While an agent is paused:

- its schedules do not fire, and nothing is lost: a schedule that came due while the agent was paused fires once when you resume;
- a run that is queued never starts, and a run that is already running is stopped;
- nobody can start a new chat turn, a topic, a delegation, a voice call or an API response with it, and the answer says the agent is paused;
- the agent's sandboxes can no longer call the model or reach repositories, so a run that was stopped cannot keep working in the background.

Messages and notifications the agent had already posted before you paused it are still delivered. A call or request that was already being answered when you paused finishes; nothing new is accepted after that.

Resuming removes the pause. Runs that the pause stopped stay stopped; they are not started again.

## Who can pause

The agent's owner. An administrator cannot pause someone else's agent, except the system agents an administrator manages. Someone the agent is shared with cannot pause it. You pause with your own sign-in or your own personal access token; an agent, and the sandbox an agent runs in, cannot pause or resume anything, including itself.

Your default agent cannot be paused.

## Pause from the command line

```
agnes agent pause <agent>
agnes agent resume <agent>
```

`<agent>` is the agent's slug or id. Pausing prints how many running runs and chat turns it stopped. Pausing an agent that is already paused, or resuming one that is not, does nothing and is not an error.

## If your administrator turns the feature off

Pausing is available while the **Let agents work on their own** setting is on in the server configuration. Turning it off stops people from pausing, but a pause that already exists stays in force until it is resumed, and resuming keeps working.
