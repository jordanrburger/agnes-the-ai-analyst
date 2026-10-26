### Added
- **An agent that needs no sandbox can run without one.** With the `inprocess_llm_runtime` switch on, an agent's
  owner can set its runtime to tools (**Runtime** in the builder's Execution section, `agnes agent update <slug>
  --runtime tools`, or `runtime` in the agent API). Its agent API, schedule, trigger and delegated runs then start
  at once inside Agnes on the in-process runtime, with only the Agnes tools the agent reaches and no shell or
  files, instead of a sandbox per run. The agent's authority, action policy, unattended approvals, the sender's
  chat limits, monthly token budget and run budget apply as before, and its runs, transcript, usage and cost show
  up in the same places. The agent's model must be a Claude model.
  Most tools load on demand through tool search, so a run's prompt stays small. Chat, Slack, the session API and
  runs with a spending mandate keep the sandbox. Every agent row now reports `runtime` and `effective_runtime`.
  See `docs/agents.md`.
