### Added
- **Agents can be started by a signed webhook.** An agent owner creates an
  inbound trigger (`agnes agent trigger create <slug>`, or
  `POST /api/v1/agents/{slug}/triggers`) and points an external system at its
  fire URL, `POST /api/v1/triggers/{trigger_id}/fire`. A delivery signed with
  the trigger's secret starts one unattended run as the agent's owner,
  recorded in the agent's runs as `trigger_kind: webhook`; the sender gets a
  `run_id`, never the answer. Three signature formats are accepted — `agnes`
  (timestamped HMAC), `github` (`X-Hub-Signature-256`) and `linear`
  (`Linear-Signature`, body timestamp) — plus an event filter, a Jinja2
  prompt template rendered in a sandbox with every payload value fenced as
  untrusted content, delivery dedupe, a per-trigger hourly rate limit and a
  1 MiB body cap. The signing secret is stored encrypted and shown once;
  `agnes agent trigger rotate` replaces it and `agnes agent trigger
  deliveries` shows what arrived. The fire endpoint is **off by default**
  (`agents.inbound_triggers.enabled`, env
  `AGNES_AGENT_INBOUND_TRIGGERS_ENABLED`) and needs the Postgres app-state
  backend and `AGNES_VAULT_KEY`. Setup guide incl. GitHub and Linear:
  `docs/agents.md` → *Inbound triggers*.
