### Added

- An experimental Copilot foreground executor starts eligible private conversations without waiting for a Docker workspace, while demanding background work keeps its isolated worker and independent Stop. Its bounded capacity includes preparations and executors awaiting verified shutdown.
- Selecting the Copilot chat engine with Docker enables persistent conversations, model routing, preparation and background work together, with existing tool approvals, caller access and budgets. An explicitly chosen agent model takes precedence.
- Eligible fresh private conversations, including ordinary chats, agent conversations and topics, keep a lightweight model with provider thinking disabled, under the same access, approvals and spending limits. This conversation does not change model tiers within an answer.
- An experimental conversation can start bounded background work on the same agent with a stronger model while the person keeps talking. Accepted work survives closing the page, keeps its own Stop request and returns one result to the originating conversation.
- A person can send a change to their background task and see whether it was received, refused or remains unconfirmed. Delivery does not undo work already started.
- Create a scoped agent and open its lasting conversation from a live conversation, and send an acknowledged update while an answer is running.
- When enabled, successful scheduled results arrive once in the owner's main conversation without another model call and remain available for follow-up questions.

### Changed

- Fast conversation guidance favors a brief useful answer before starting independent background work and keeps internal task identifiers out of ordinary replies.
- Eligible fixed Copilot conversations can reuse an exact read-only CLI package across workspace starts, avoiding a full package upload while preserving restored history and the checked installer fallback.
- Selected Copilot conversations prepare a fresh private workspace and connect the chat when opening it, before the first question and without a paid model call. Send reuses that connection. Preparation and startup use a subtle pulsing input outline in both looks across chats and agent conversations, with no startup banner or extra space inside the field. Typing, sending and changing the agent or memory choice remain available. Unused empty preparations are cleaned up.
- Background results can arrive while another answer streams without replacing that answer or its Stop target. Their run details retain task-update receipts; waiting runs are labelled Queued.
- Eligible background tasks wake result delivery as soon as they finish and refresh the open conversation and run card without interrupting another answer. Existing delivery and history polling recover missed notifications.
- Fast Copilot conversations load tools as needed and discover further capabilities with their individual approvals and limits. Public replies stay focused on the user's question and language.
- Opening an agent conversation prepares its local executor and tool metadata while the user composes. Copilot revalidates the current model and context before answering and gives a brief next step before tools, except where a fixed response format is required.
- Fresh managed Copilot Web sessions skip an unused personal marketplace export while retaining their current scoped session export, workspace initialization and corporate memory. The local CLI checks for its staged wheel more promptly.
- When early admission is enabled, compatible Web clients save questions before the runner is ready and deliver them once through the governed turn queue. Queued Stop, startup expiry and access changes preserve truthful saved-message status without replaying uncertain execution.
- Automatic Copilot model choice distinguishes routine lookups from critical reviews and asks for the stronger reasoning step before proofs, counterexamples or independent correctness checks.

### Fixed

- A later message can update an active background task from an experimental Copilot foreground executor, while stale or mismatched conversation credentials remain refused.

- Owners can read the status of newly started background tasks.
- Background run cards show Stop whenever the selected harness supports cancelling that run, including when older standalone switches are off.
- Instance settings include the Copilot model tiers, background budget and scheduled-result delivery controls.
- New conversations no longer get stuck after their first message when background work is enabled.
- Copilot sandbox startup can reuse the exact preinstalled CLI package after checking its installed files, including in login shells, while retaining offline installation for older or mismatched images.
- CLI package verification checks each trusted directory once per invocation while continuing to validate every installed file and its content hash.
- Sandbox image updates refresh their host build helpers and verify their private base image before application publication.
- Copilot can start automatic history maintenance earlier using the logical model's pricing threshold and actual session metadata, while preserving its context limits.
- Fresh Copilot conversations can reopen during preparation before their first question without losing the native session.
- Copilot settles automatic history maintenance before finishing an answer, preserves completed text on maintenance failure, and closes an uncertain executor before processing the next question.
- Conversation preparation avoids resolving every recent conversation's scope when corporate-memory updates only need to reach open turns.
- Agents using their owner's full scope keep corporate-memory delivery tracking when delivery fails.
- Copilot retains a clear monthly or run-budget refusal instead of a generic HTTP error, including after reload, while later Stop requests keep their stopped outcome. Local CLI wheel installation skips package-index and pip-version checks.
- Internal chat runtime state stays hidden from session file listings and downloads, including file aliases.
- Agent creation guidance distinguishes named data packages from Collections and confirms the selected Library resource.
- Completed chat answers keep their successful state after late engine errors. Temporary gateway outages reconnect without resending accepted messages, and shutdown avoids crash notices or unintended respawns.
- Completed Copilot runs remain readable in run lists and details.
- Mixed-model costs use the recorded calls and prices instead of the last model. Missing accounting is marked partial or unavailable across chat costs, administration, exports and the CLI; known token usage is preserved when ledger records are incomplete. Routed responses also record bounded output identifiers and public-text digests so observed business steps can be traced to the actual model without recording private reasoning.
- Copilot run details reconcile physical call costs that arrive after Stop. The web drawer, API, CLI and MCP distinguish recorded, partial and unavailable accounting while preserving known usage and stored prices.
- Verified scheduled results appear once with their own actions and **Show in chat** navigation, including when history hides internal identifiers. Automatic delivery stays inside Agnes without an extra Slack setup message.
- Stop requests are recorded before signalling the current turn, and interrupted Copilot answers retain their stopped outcome after reload. Answers that finished first keep their completed outcome; interrupted tools never imply that earlier effects were undone.
- Confirmed Stop labels interrupted steps and queued questions as Stopped while preserving genuine tool errors and the warning that effects may have occurred.
- Reloading a conversation restores Stop for saved questions that are still waiting for the agent to start.
- Pending questions continue fairly past blocked conversations, and cancelled or failed startup cannot remove a replacement runner or its references. Enabled Copilot workspace preparation no longer blocks receiving new questions; preparation is serialized per user and cancellation settles its file work before shutdown.
- Paused conversations renew durable ownership before checking their runner, preserving their existing references when renewal fails and fencing stale owners before resuming.
- Outdated native runners are recreated through the existing continuity path, with actual runtime readiness and matching gateway/sidecar identity checks.
- The sandbox relay announces closed HTTP connections correctly. Restored Copilot conversations retain supported thinking-history controls through Vertex, so an outdated reasoning block does not prevent the next answer while messages and tool results remain available.
- Upgrades from earlier Copilot deployments preserve saved chat turns and background runs while applying intervening upstream schema changes and repairing their migration history.
- Follow-up questions remain clearly attributed to the current user after earlier agent results are supplied as context, without treating those results as instructions or approvals.
- Background results retain their verified origin after history reload and appear once while another answer streams, without changing that answer’s Stop target.
- Copilot runtime preparation keeps its quiet input outline until the executor reports readiness or preparation expires. Transport heartbeats, capability metadata and preparation acceptance do not finish it.
- The input stays in place while a new chat loads its available-data summary and suggested questions.
- Reopening an existing conversation keeps the input available and ends its preparation outline when the current executor is already ready.
