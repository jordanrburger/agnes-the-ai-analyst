# Desktop agents (Claude Code and similar)

On a desktop there are no wallet tools in the session: the agent buys through
the `agnes` CLI with its own **agent token**, never with the person's login. A
person's login is refused for buying on purpose (`wallet_requires_agent`).

## Getting an agent token (the person does this)

1. The agent's owner opens Agents, picks the agent and, in its Spending
   section, uses **Create agent token for desktop use** (name, expiry of 30
   days, 90 days or a year). The token is shown once.
2. Only an agent with its own scope can get one. An agent that can reach
   everything its owner can (such as the default agent) is refused
   (`agent_not_selected_mode`); the owner narrows the agent's scope first.
3. The owner gives that agent a standing mandate (see `mandates.md`). The agent
   token spends the standing mandate its owner gave it.
4. Keep the token in its own config directory so it does not replace the
   person's login, and import it without echoing it:

```bash
export AGNES_CONFIG_DIR=~/.config/agnes-<agent>
agnes auth import-token --server <server-url> --skip-verify
```

Never ask for the token in chat. If `wallet status` answers
`wallet_requires_agent` or `caller_unresolved`, the token is not an agent token,
or it is revoked or expired, or the agent was deleted or its owner deactivated.

## Commands with the agent token

| Command | What it does |
|---|---|
| `agnes wallet status [--json]` | The mandate's task, remaining and outstanding amounts |
| `agnes wallet discover [QUERY] [--max-usd 0.05] [--limit 20]` | Search the x402 catalog |
| `agnes wallet buy <url> --max-usd <usd> --purpose "..." --expect "..." --quote` | Quote; nothing is paid |
| `agnes wallet buy <url> --max-usd ... --purpose ... --expect ... [--method --data --data-file --header]` | Buy |
| `agnes wallet buy ... --idempotency-key <key>` | Retry the same purchase without paying twice |
| `agnes wallet access buy --amount 1 --purpose "..." [--share ...] [--renew <id>] [--quote]` | Buy prepaid access |
| `agnes wallet access list`, `show <id>`, `call <tool> --arguments '<json>'` | Use prepaid access |

`agnes wallet buy` prints `idempotency key: <key>` to stderr before it sends
anything. Exit codes: `0` quoted or delivered, `2` refused (nothing paid, read
the code), `3` connection lost with the outcome unknown (rerun with the same
`--idempotency-key`, never a new one), `1` anything else: paid but not
delivered (`paid=true delivered=false`), or an error such as
`wallet_requires_agent`.

## What an agent token cannot do

- Read purchase history (`wallet_history_agent_token`): the person runs `agnes
  wallet purchases` with their own login instead. So after `purchase_in_flight`
  wait and retry with the same idempotency key, and after `duplicate_intent`
  rerun the earlier command with its own key, rather than checking history.
- Create, edit or revoke a mandate, or touch an allowance
  (`agent_pat_not_allowed`).
- Read finance data or use any finance control, even when the owner is in
  finance.
- Create another token.
