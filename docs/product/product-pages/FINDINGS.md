# Product and documentation findings (side effects of writing the pages)

Found while verifying the product pages against code at commit 9010741966
(2026-10-09). None is fixed by the pages; each needs its own follow-up.

| # | Finding | Evidence | Suggested action |
|---|---|---|---|
| 1 | `/how-it-works` says you can "Ask Agnes" in Slack & Telegram; the Telegram bot only delivers notifications (commands /start, /whoami, /status, /test, /help). | `services/telegram_bot/`, `app/web/templates/how_it_works.html` | Fix the wording on /how-it-works. |
| 2 | Memory mining is a placeholder: admin-started only, one generic "Session insights" proposal per opted-in person, does nothing while `corporate_memory_v2` is on. User docs imply real extraction from sessions. | `app/api/memory_mining.py` | Fix `app/user_docs/corporate-memory.md` / privacy doc, or build the extraction. |
| 3 | `stack_auto_membership` defaults to `False` in code, while its description and CLAUDE.md say auto-membership is the default since Wave 0. | `app/switches.py`, `CLAUDE.md` | Decide which is true; fix the other. |
| 4 | `agnes agent token <slug>` and `agnes auth token create` are documented, but token creation needs an interactive browser session; a CLI logged in with a PAT gets `403 interactive_session_required`. | `app/api/tokens.py`, `app/auth/dependencies.py`, `app/user_docs/agents.md` | Fix docs, or allow token creation from a full-surface PAT. |
| 5 | The only UI to issue an agent token appears to be the agent's Spending panel (wallet). Without the wallet there may be no UI path. | `web/src/features/agent-builder/SpendingSection.tsx` | Verify on devel; add a token control to the agent page if missing. |
| 6 | Shared chats (co-drive) work over the API, but the web chat has no Invite control. | `app/api/chat_copresence.py` | Product decision: build the Invite UI or keep API-only. |
| 7 | Unattended runs from triggers, watches and the agent API that auto-deny a tool approval end `needs_attention` but raise no badge or notification; only scheduled runs do. | technical page §6, `agent_schedule_attention` | Product decision: notify for all unattended runs? |
| 8 | Non-admin users have no CLI command to list their groups; `agnes artifact share --group` needs a group id (not a name), unlike `agnes app share --group`. | `cli/commands/artifact.py`, `app/api/sharing.py` | Accept group names in `artifact share`, or add `agnes groups list`. |
| 9 | Glossary forbids "Flea Market", but marketplace templates and the guide still show it. | `GLOSSARY.md`, marketplace templates | Rename the UI label to Store. |
| 10 | Run statuses `needs_input` and `expired` exist in the status list and UI but no code writes them. | `src/agent_runs.py` | Remove or implement. |
| 11 | `docs/architecture.md` is partly stale (still mentions the `da` CLI). | `docs/architecture.md` | Refresh or point to `docs/c4/MODEL.md`. |
