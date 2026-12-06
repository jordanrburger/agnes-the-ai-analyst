---
title: Your {{ brand }} skills in Grok Bot
summary: Set up a Grok Bot from Home so the skills you can use in {{ brand }} are on the Bot's own computer and stay current.
section: Using {{ brand }} in your tools
order: 25
requires: grok_bot_skills
---

A Grok Bot reads its skills from a folder on its own computer. {{ brand }} fills
that folder with the skills you are allowed to use, and keeps them current.

## Set it up from Home

1. Open [Home](/home), pick **Grok Bot** under *Which agent are you using?*. The option
   **Copy my skills into the Bot** is on by default; untick it if the Bot should only get your data.
2. Copy the prompt and paste it into a conversation with your Bot.

The Bot installs the `agnes` command-line tool on its own computer, signs in with the
one-time code in the prompt (there is no token for you to create or paste), creates the
workspace folder, downloads the data you are allowed to see and your skills, and adds a
background loop that updates them every 5 minutes. It asks before using a folder that already
holds files. Start a new conversation afterwards: a Bot reads its skills when a
conversation starts, so a skill added in the middle of one shows up in the next.

## What you get

With **Copy my skills into the Bot** on, the Bot marks itself as opted in (a file
`~/.agnes/grok-bot-skills`) and `agnes update` copies the skills from your {{ brand }}
marketplace into the Bot's skill folder. To change your mind, set the Bot up again from Home
with the option changed: the new prompt opts the Bot in or out. Skills already copied stay. Skills you lose access to are removed
on the next run. A skill folder the Bot owner created by hand is never
overwritten. If two plugins ship a skill with the same name, both arrive and the
plugin name is added to the second folder name.

## Keep it current

A Bot computer has no `cron`, so the setup starts a small background loop that runs
`agnes update --quiet` every 5 minutes. It prints nothing, does not touch your
conversations and costs no usage, because it is a plain process, not a Bot task. Ask the
Bot to run `cat ~/.agnes/grok-bot-update.last`: the time is at most about 6 minutes old
while the loop runs. To refresh at once, ask it to run `agnes update`. The loop ends when
the Bot's computer is recreated; paste the Home prompt again and it starts again, as
every step is safe to repeat and the stored sign-in is reused.

## Set it up by hand

Ask your Bot to run these in its shell, with the one-time code from the Home prompt:

```bash
curl -fsSL {{ server_url }}/cli/install.sh | bash
mkdir -p ~/agnes && cd ~/agnes && agnes init --server-url {{ server_url }} --setup-code <CODE>
mkdir -p ~/.agnes && touch ~/.agnes/grok-bot-skills
agnes update
```

The `touch` line opts the Bot in to skills. For a Bot that should only get your data, run `rm -f ~/.agnes/grok-bot-skills` instead; that also switches skills off on a Bot that was opted in earlier.

`agnes init` creates the workspace folder once; afterwards `agnes update` works from any folder.

## Skills with the same name

When several of your plugins carry a skill of the same name, the Bot gets one copy under that name if
the copies are identical. Copies that differ are written side by side, each with its plugin's name
appended.

## Limits

- Only the Bot's own computer is filled. A folder on your laptop is not read by
  a Bot, even when it runs commands there.
- Session sync is not part of this setup: {{ brand }} does not upload a Grok Bot's conversations.
- Only the default CLI profile is synced; a named profile leaves the Bot's skill folder alone and
  `agnes update` reports a `grok-bot-skills` row marked skipped. A computer already set up for another
  server needs that setup removed first.
- The update loop runs while the Bot's computer runs. If it stops, paste the Home prompt again.
- The Bot has to reach {{ brand }} from its computer. On a private instance, ask
  your administrator how a Grok Bot reaches it.
- A skill that calls a service on a private network works only where that
  service is reachable.
