---
title: Using {{ brand }} from Codex
summary: Set up {{ brand }} for the Codex command-line tool, trust its hooks once, and run agnes commands and upload sessions from a Codex workspace.
section: Using {{ brand }} in your tools
order: 25
---

{{ brand }} works with Codex as well as Claude Code. Codex gets your data
tools, your skills and plugins, and the same session upload, from the same
workspace folder. Nothing about your Claude Code setup changes.

This page covers the Codex command-line tool. The Codex IDE extension shares
the same configuration, but it has no plugins and does not run hooks, so only
the instructions and the `agnes` tools apply there.

## Install

You need the `agnes` command-line tool (see
[The {{ brand }} CLI and Claude Code](/documentation/cli-and-claude-code)),
`git`, and Codex itself:

```bash
npm i -g @openai/codex
```

On macOS, the Codex that comes with the ChatGPT desktop app works too: the
`agnes` tool finds it inside the app even when `codex` is not on your `PATH`,
and it reads the same `~/.codex/config.toml`.

### Guided setup

On the home page, pick **Codex** as your agent. The prompt it gives you tells
the agent to install the CLI and run the onboarding for Codex. You can also
fetch that document directly: `{{ server_url }}/llms.txt?agent=codex`.

### Manual setup

From the folder you want to use as your workspace:

```bash
agnes auth login --server {{ server_url }}
agnes onboard --server-url {{ server_url }} --workspace . --client codex
```

If you already have a Claude Code workspace, run the same `agnes onboard`
command from that folder. It adds the Codex files and leaves Claude's alone.
To keep both, add `--client claude-code --client codex`. `agnes onboard` is
safe to run again.

### Server tools only

If you only want {{ brand }}'s server tools in Codex — no data on your laptop,
no skills, no session sync — connect the server and sign in through your
browser:

```bash
codex mcp add agnes_server --url {{ server_url }}/api/mcp/http
```

`codex mcp login agnes_server` signs you in again. Running the guided setup
later takes this entry over; you do not need to remove it first.

## Review the hooks once

After onboarding, restart Codex in the workspace folder, then run `/hooks`
inside Codex once and trust the two {{ brand }} hooks (session start and
session end). Codex only runs a hook after you have reviewed it, and
{{ brand }} never does that for you. Until you do, `agnes global status` shows
the hooks as `awaiting_review`.

The review lasts across {{ brand }} upgrades.

## What Codex gets

- **Instructions.** The workspace's `AGENTS.md` tells Codex how to find and
  query your data. A short block in `~/.codex/AGENTS.md` does the same in other
  folders.
- **The `agnes` tools.** Two Codex MCP servers offer the data tools. The hosted
  one, `agnes_server`, has catalog, schema, metrics, glossary, documentation and
  the rest of the server-side tools; it signs in with your {{ brand }} login through
  `agnes mcp headers`, so no token is stored in Codex's settings. The local one,
  `agnes`, has query, snapshots and pull. Codex starts it for you.
- **Skills and plugins.** The skills in your workspace, and the plugins in your
  stack, load in a new Codex session. Plugin sub-agents are not available in
  Codex. When Codex cannot read a plugin's manifest, the rest of your plugins
  still install, `agnes update` names that plugin as refused by Codex with
  Codex's reason, and `agnes global status` lists it as missing. Updating Codex
  fixes most of these; otherwise ask the plugin's author to fix its
  `plugin.json`.
- **Session upload.** Your Codex sessions in the workspace are uploaded when a
  session ends, like Claude Code sessions.

## Run `agnes` commands from Codex

Codex runs commands in a sandbox with no network. `agnes onboard` adds a
narrow exception to the workspace's `.codex/config.toml`: commands can reach
your {{ brand }} server and nothing else, and can write the folders where
{{ brand }} keeps its login. Codex asks you to trust the folder the first time
you open it.

Inside the workspace you can then ask Codex to run `agnes catalog`,
`agnes query "SELECT …"` or `agnes pull` like any other command. The `agnes`
tools work either way.

On Windows the exception covers only the folders, not the network: Codex
there refused every command with the network exception on an account without
administrator rights. An `agnes` command that calls your {{ brand }} server
asks for your approval each time, and `agnes doctor` shows this as `degraded`.
The `agnes` tools are not affected.

To run `agnes` commands from Codex in any folder, not only the workspace:

```bash
agnes global enable --client codex --cli-access
```

This widens what Codex commands may do in every folder, so it is off by
default; `--no-cli-access` takes it back. To make a Codex session fail to
start when the `agnes` tools cannot, instead of running without them, add
`--mcp-required`.

## Upload your sessions

Sessions are uploaded automatically when the hooks are trusted. To upload them
by hand:

```bash
agnes push --client codex --workspace .
```

When your workspace policy sets `"session_content_export"` to `false`, a Codex
session started there or in one of its subfolders is marked private as it
starts. This needs the session start hook: until you have trusted it, nothing
is marked and those sessions keep their content. Sessions in other folders are
unaffected. {{ brand }} servers support this policy; `agnes update` installs the
workspace hook. See
[Privacy and your data](/documentation/privacy-and-your-data).

Run it from the workspace whose sessions you want to upload: `--workspace .`
picks the workspace you are in. Without it, `agnes push` uses the workspace you
set up last.

Some sessions are never uploaded:

- Sessions you started in a subfolder of the workspace, not its root.
- Sessions you resumed from another folder. The whole session is skipped, so
  another project's conversation is never sent.
- Sessions on your private list. To put the current session on it, ask Codex
  to run `agnes mark-private`. See
  [Privacy and your data](/documentation/privacy-and-your-data).

## Disable

To remove Codex from {{ brand }} everywhere:

```bash
agnes global disable --client codex
```

To remove only the files in one workspace:

```bash
agnes init --remove-client codex
```

Both remove exactly what {{ brand }} wrote and leave the rest of your Codex
configuration as it was. Removing Codex from a workspace puts `CLAUDE.md` back as
it was before, unless you edited the instructions since. Disabling Codex
everywhere also takes back the workspace marker {{ brand }} added to Codex's
project-root settings; if you keep a Codex workspace, the next `agnes update`
there adds it back.

## Tips

- If the first question fails with "model is not supported when using Codex
  with a ChatGPT account", start Codex with a model your account offers, for
  example `codex -m gpt-6-luna`, or set `model` in `~/.codex/config.toml`.
  `codex debug models` prints the model catalog Codex uses for your account.
- Run Codex from the workspace folder. A folder inside it is treated as its own
  project if it is a git repository.
- If `agnes doctor` reports a problem, it names the fix. A `.agnes/workspace.json`
  file in your home folder or above the workspace is the one to remove.
- Codex reads about 32 KB of project instructions by default and drops the
  rest without saying so. When the workspace instructions get close to that,
  {{ brand }} raises the limit for this workspace to 64 KB
  (`project_doc_max_bytes` in the workspace's `.codex/config.toml`). A value you
  set there yourself is left alone, and `agnes doctor` warns when the
  instructions get close to whichever limit applies.
