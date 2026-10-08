### Added
- Agent run transcripts: `agnes agent run show <agent> <run-id> --transcript`, `GET /api/v1/agents/{slug}/runs/{run_id}/transcript` and the MCP tool `agent_run_transcript` return what one run said and did — its messages, every tool call with its result, and the purchases it made (amount, merchant, state, refusal; never the URL, headers or bodies). Readable by the person who started the run when it ran as them, by the agent's owner for runs that ran as the owner, and by an Admin; anyone else gets `403 run_transcript_forbidden`. Long values are cut with explicit markers, pages are bounded, and each read or refusal is audited (`agent_run.transcript_view`, `agent_run.transcript_denied`). Postgres app-state only.

### Changed
- In the run list and run detail of a shared agent, a person the agent is shared with sees the prompt, summary, errors and usage only for runs they started themselves; for other people's runs they see that the run happened, its status and its timestamps (`content_withheld: true`). The owner and Admins see every run as before.
- A chat turn with an agent now records its turn id on the run, so its transcript covers exactly that turn.
- Header masking in tool cards and transcripts now also hides x402 payment headers (`X-PAYMENT`, `PAYMENT-SIGNATURE`, `X-PAYMENT-RESPONSE`).
