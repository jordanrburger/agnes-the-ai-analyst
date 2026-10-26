---
title: Instruction history
summary: See every earlier version of an agent's instructions and restore one, without losing the version you replace.
section: Building with Agnes
order: 13
requires: agent_instruction_history
---

## What it keeps

Every time an agent's **Instructions** change, {{ brand }} keeps the earlier
version. Each version is an *Instruction Revision*: the text, when it changed,
who changed it, and how:

- **Edited**: someone saved new instructions, in the builder, the CLI or the
  API.
- **Restored**: someone brought back an earlier version.
- **Starting point**: the instructions the agent already had when the history
  began, or the built-in rules {{ brand }} gives a Personal agent.

A save that leaves the instructions as they were adds nothing. Versions are
never deleted.

## Seeing the history

Open the agent in the builder at `/agents` and expand **Instruction history**
under **More settings**. Only the agent's owner sees the section. The newest
version is marked **Current**. **View** shows a version's full text.

If the agent takes its instructions from an artifact or from a file in the
template repository, the section says so: the versions listed are the
instructions it keeps as a fallback, not the ones it follows.

## Restoring a version

Select **Restore** on a version. The agent follows it from the next
conversation it starts, and a conversation already running keeps what it
started with. The restore is saved as a new version, so the one you replaced
stays in the history and you can restore it in turn.

Save or discard unsaved changes in the builder before restoring.

Only the agent's owner can restore. You cannot restore an agent whose
instructions come from a file in the template repository: change them there.

## From the CLI

```bash
agnes agent revisions list my-agent
agnes agent revisions show my-agent <revision id>
agnes agent revisions restore my-agent <revision id>
```

`agnes agent instructions` is a different command: it manages your own
[standing instructions](/documentation/standing-instructions) for an agent.
