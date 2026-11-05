---
title: Your {{ brand }} skills in Grok Bot
summary: Keep the skills you can use in {{ brand }} available to a Grok Bot, on the Bot's own computer, with one command.
section: Using Agnes in your tools
order: 25
requires: grok_bot_skills
---

A Grok Bot reads its skills from a folder on its own computer. {{ brand }} fills
that folder with the skills you are allowed to use, and keeps them current.

## What you get

On a Grok Bot computer, `agnes update` copies the skills from your {{ brand }}
marketplace into the Bot's skill folder. Skills you lose access to are removed
on the next run. A skill folder the Bot owner created by hand is never
overwritten. If two plugins ship a skill with the same name, both arrive and the
plugin name is added to the second folder name.

## Set it up

Ask your Bot to run these in its shell. Sign in with a personal access token and
keep it out of the chat: create one in [your API settings](/settings/api), then give it
to the Bot through a secret field, not as a message.

```bash
curl -fsSL {{ server_url }}/cli/install.sh | bash
agnes auth import-token --server {{ server_url }}
mkdir -p ~/agnes && cd ~/agnes && agnes init --server-url {{ server_url }}
agnes update
```

`agnes init` creates the workspace folder once; afterwards `agnes update` works from any folder.

Start a new conversation afterwards. A Bot reads its skills when a conversation
starts, so a skill added in the middle of one shows up in the next.

## Keep it current

Run `agnes update` again whenever skills change, or ask the Bot to run it for
you. The skills of a Bot that lost its tools after the computer was recreated
come back with the same commands.

## Limits

- Only the Bot's own computer is filled. A folder on your laptop is not read by
  a Bot, even when it runs commands there.
- Only the default CLI profile is synced; a named profile leaves the Bot's skill folder alone.
- The Bot has to reach {{ brand }} from its computer. On a private instance, ask
  your administrator how a Grok Bot reaches it.
- A skill that calls a service on a private network works only where that
  service is reachable.
