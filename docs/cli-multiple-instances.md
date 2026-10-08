# Using the CLI against more than one instance

One `agnes` install can serve several Agnes instances side by side through
**CLI profiles**. A profile is a named pair of a server and a sign-in, with its
own workspace, hooks, MCP server and plugin marketplace. The setup you already
have is the profile `default`; nothing about it changes.

The model in one sentence: **inside a workspace, its profile; outside, the
`AGNES_PROFILE` environment variable, else `default`; `--profile` overrides
both.**

## Quick start

```bash
# Your existing instance stays the default profile.
agnes auth whoami

# Add a second instance as the profile "acme" and set up its workspace.
agnes --profile acme auth login --server https://agnes.acme.example.com
mkdir -p ~/work/acme && cd ~/work/acme
agnes --profile acme init --server-url https://agnes.acme.example.com

# Inside that workspace a plain command reaches acme.
agnes catalog
# Anywhere else, name the profile.
agnes --profile acme query --remote "SELECT 1"

agnes profile list     # every profile, its server, sign-in and workspace
agnes profile show     # which profile this command runs as, and why
```

`--profile` is accepted before or after the command (`agnes --profile acme
pull`, `agnes pull --profile acme`, `--profile=acme`). A name is 1-32 lowercase
letters, digits and hyphens, starting with a letter or digit.

## Which profile a command runs as

First rule that applies wins:

| Rule | Profile | `agnes profile show` says |
|---|---|---|
| Inside the chat sandbox (`AGNES_SESSION_ID` set) | `default` (the sandbox's own credentials) | `sandbox` |
| `--profile <name>` given | that name | `--profile` |
| The current directory (or a parent) is a workspace with a profile marker | the marker's profile | `workspace marker (<path>)` |
| The current directory (or a parent) is a workspace without a marker | `default` | `unmarked workspace (<path>)` |
| `AGNES_PROFILE` is set | its value (`""` and `default` mean `default`) | `AGNES_PROFILE` |
| Otherwise | `default` | `default` |

A named profile has to exist before a command can use it. `agnes auth`,
`agnes init`, `agnes onboard`, `agnes config` and `agnes setup` create it;
every other command fails with the list of existing profiles.

## Where each profile keeps its state

| State | `default` | Profile `acme` |
|---|---|---|
| Server, sign-in, update caches, error log | `~/.config/agnes/` (or `$AGNES_CONFIG_DIR`) | `~/.config/agnes/profiles/acme/` |
| Workspaces this machine bound to the profile | `~/.config/agnes/workspaces.json` | `~/.config/agnes/profiles/acme/workspaces.json` |
| Bootstrap token, marketplace clone | `~/.agnes/` | `~/.agnes/profiles/acme/` |
| Marketplace name in Claude Code | `agnes` | `agnes-acme` |
| Rollback wheels, `install.lock` | `~/.config/agnes/` (shared by all profiles: there is one binary) | same |

`AGNES_CONFIG_DIR` keeps its meaning: it moves the whole tree, profiles
included. Set but empty, it means the default `~/.config/agnes/`, never the
current directory.

## A workspace belongs to one profile

`agnes init` writes `.claude/agnes/profile.json` into the workspace, naming the
profile and the server it was set up for, and records the workspace in that
profile's own state. A named profile also gets a short managed block at the end
of the workspace `CLAUDE.md`, so the agent knows which instance a plain
`agnes …` reaches.

A command that would use a workspace bound to another profile is **refused**,
never warned about. The error names both profiles and both servers:

```
error: workspace /home/me/work/acme is bound to CLI profile 'acme' (https://agnes.acme.example.com), but this command runs as profile 'default' (https://agnes.example.com)
Run it as the workspace's profile: agnes --profile acme <command>; or re-bind the workspace: agnes --profile default init
```

The same refusal covers a profile that no longer exists, a profile now pointed
at a different server than the one the workspace was set up for, and a marker
this machine did not write (a workspace copied from elsewhere, a cloned
repository, or a workspace that was moved). In each case the remedy is
`agnes --profile <name> init` in that directory, run only if you trust it.
`agnes query` never falls back to the server after such a refusal; it tells you
the `--remote` form for the profile you asked for instead.

Re-running `agnes --profile <other> init` in a workspace re-binds it and says
so.

## Plugins and the marketplace

Claude Code names a marketplace by the `name` in its manifest, so a named
profile's clone is renamed to `agnes-<profile>` before it is registered and
after every refresh. After registering, the CLI reads the registration back
(`claude plugin marketplace list --json`, the text listing on an older
Claude Code). When Claude Code did not register `agnes-<profile>` for that
clone, plugin sync is skipped for the profile with a warning; data commands
(pull, push, query, MCP) are unaffected.

## Self-upgrade

There is one `agnes` binary, so only the `default` profile upgrades it
automatically. A named profile prints the "new version available" notice once
per version and `agnes update` reports the CLI step as skipped; run
`agnes self-upgrade` to upgrade from any profile. Every install takes the shared
`install.lock` and re-checks the installed version first, so two profiles never
install at once and a second run does not reinstall what the first one did.

## The global layer (`agnes global enable`)

Several profiles can serve data in every repository at once: each enabled
profile gets its own user-scope MCP server (`agnes`, `agnes-acme`, plus
`agnes_server` / `agnes_server-acme` for the hosted one when the server offers
hosted MCP) and its own pair of
SessionStart hooks, which carry `--profile <name>`. The `default` entries are
exactly what earlier versions wrote. The rails block in `~/.claude/CLAUDE.md`
lists the enabled instances once more than one is on.

User-scope **plugins** come from one profile only. The first profile to enable
the global layer owns them; another profile's `agnes global enable` reports
the plugins stage as skipped and installs its MCP server and hooks anyway.
`agnes --profile <owner> global disable` hands the plugins over.

## Installing straight into a profile

```bash
curl -fsSL https://agnes.acme.example.com/cli/install.sh | AGNES_PROFILE=acme bash
```

The script checks the name before downloading anything and writes the server
into that profile's `config.yaml`. Without `AGNES_PROFILE` it behaves exactly as
before.

An existing `config.yaml` is read as YAML before anything is written:

| Existing `server` | What the installer does |
|---|---|
| none | adds this server, keeps every other key |
| the same server | leaves the file as it is |
| another server | leaves the file as it is and prints the `AGNES_PROFILE=<name>` command for a second profile |
| unreadable, malformed, duplicated or not a string, or a file with `---`, `...` or `%` document markers | leaves the file as it is, prints the same hint, exits non-zero |

Scheme and host are compared case-insensitively and a trailing slash is
ignored; the path is compared case-sensitively, and an explicit port (even
`:443`) makes it a different server. The CLI program itself is still
reinstalled from this server, so it can change version.

## Removing a profile

`agnes profile remove acme` revokes the profile's own token on its own server,
takes down its global-layer entries, unregisters its marketplace from Claude
Code and deletes its two directories. Workspaces stay on disk; re-bind one with
`agnes --profile <name> init`. `default` cannot be removed (use
`agnes auth logout`).

## Do not switch with `AGNES_SERVER` alone

`AGNES_SERVER` changes where requests go, but not which credential is sent.
A saved sign-in records the server it was issued for (`token.json`'s
`server`). When the CLI is pointed at a different server, through
`AGNES_SERVER` or `agnes config set-server`, it does not use the saved token:
it prints a warning and uses `AGNES_TOKEN` if set, otherwise it acts signed
out. Signing in again moves the saved server along with the token. Setting
`AGNES_SERVER` and `AGNES_TOKEN` together is the headless form; see
[`HEADLESS_USAGE.md`](HEADLESS_USAGE.md). Use a profile per instance instead.

## Migrating from one `AGNES_CONFIG_DIR` per instance

The earlier recipe gave each instance its own `AGNES_CONFIG_DIR` and a shell
alias. It keeps working; nothing breaks when you upgrade. To move to profiles:

1. Sign in once per extra instance as a named profile:
   `agnes --profile acme auth login --server https://agnes.acme.example.com`.
2. In that instance's workspace run `agnes --profile acme init` so the
   workspace gets its marker (and drop the `AGNES_CONFIG_DIR` entry from the
   workspace's `.claude/settings.json` `"env"` block if you added one).
3. Remove the alias and the old configuration directory.

## Limits

- **Codex.** Codex plugins follow the active profile (clone and marketplace
  name), but the Codex global layer — its MCP entry, hooks and rails — is not
  per profile yet: it follows only the `default` profile, and
  `agnes --profile <name> global enable --client codex` is refused.
- **Workspace hooks** stay `agnes update` / `agnes push` without a profile:
  Claude Code runs hooks in the session's current directory, which is the
  workspace, so they resolve the workspace's profile. A session that `cd`s out
  of the workspace before it ends runs its SessionEnd push as the profile of the
  new directory; the next session's push catches up.
- **Start Claude Code in the workspace folder itself.** Claude Code reads a
  project's `.claude/settings.json` only from the directory it was launched
  in, so a session started from a subfolder of a workspace runs none of the
  workspace's hooks (no update at session start, no push at the end). This is
  Claude Code behaviour and predates profiles, but with several instances it
  decides which instance a session talks to.
- **The two default MCP servers differ inside a named profile's workspace.**
  The user-scope `agnes` MCP server (stdio, no `--profile`) runs in the
  session's directory and follows the workspace's profile there. The hosted
  `agnes_server` MCP server's credential helper runs in Claude Code's
  configuration directory, so it always uses the `default` profile. Each named
  profile with the global layer on has its own `agnes-<profile>` entry, plus
  `agnes_server-<profile>` when its server offers hosted MCP
  (`claude-http-mcp` feature), and those always reach that profile.
