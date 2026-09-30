# Using the CLI against more than one instance

The CLI has no built-in instance switcher. All of its state lives in one
directory, `~/.config/agnes/`: `config.yaml` holds the server, `token.json` the
sign-in, and `sync_state.json` the sync state. Signing in to a second instance
overwrites the first one's files.

## One config directory per instance

`AGNES_CONFIG_DIR` moves that directory. Give each instance its own and sign in
once per directory:

```bash
AGNES_CONFIG_DIR=~/.config/agnes-one agnes auth login --server https://one.example.com
AGNES_CONFIG_DIR=~/.config/agnes-two agnes auth login --server https://two.example.com
```

Then use a shell alias per instance:

```bash
alias agnes-one='AGNES_CONFIG_DIR=~/.config/agnes-one agnes'
alias agnes-two='AGNES_CONFIG_DIR=~/.config/agnes-two agnes'

agnes-two auth whoami   # confirms which instance and account you are on
```

## Do not switch with `AGNES_SERVER` alone

`AGNES_SERVER` changes where requests go, but not which credential is sent.
A saved sign-in records the server it was issued for (`token.json`'s
`server`). When the CLI is pointed at a different server, through
`AGNES_SERVER` or `agnes config set-server`, it does not use the saved token:
it prints a warning and uses `AGNES_TOKEN` if set, otherwise it acts signed
out. (Older CLI versions sent the saved token to the other server anyway.)
Signing in again moves the saved server along with the token. Setting
`AGNES_SERVER` and `AGNES_TOKEN` together is the headless form; see
[`HEADLESS_USAGE.md`](HEADLESS_USAGE.md).

## Limits

- **Workspace hooks.** `agnes init` writes plain `agnes update` / `agnes push`
  hooks into the workspace's `.claude/settings.json`, with no instance in them.
  Keep a separate workspace per instance, and set `AGNES_CONFIG_DIR` in that
  workspace's `"env"` block in `.claude/settings.json`. Do not edit the hook
  commands: `agnes update` rewrites them.
- **Marketplace.** The plugin marketplace is one clone (`~/.agnes/marketplace`)
  registered in Claude Code under one name, `agnes`. Two instances cannot serve
  plugins side by side; the last one refreshed wins.
