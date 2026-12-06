# /chat feature parity: Jinja → React

This checklist is the source of truth for flipping `/chat` to React. It applies decision D10
(`.claude/rules/frontend-decisions.md`: a migration drops no control the Jinja page has) and is
tracked in keboola/agnes-the-ai-analyst#3132. The flip is gated on every row being ticked. Each
row names a user-visible control, state or message and where the Jinja head implements it
(`chat.html` id, or a function in `app/web/static/js/chat.js` or one of its modules). Tick `[x]`
when the React head covers the row. Tick a deliberate difference too, and add "(decided: …)" with
the reason.

## Slice 1 — shell, transcript, stream, send

### Page shell and header

- [x] Browser title "Chat — {instance}" — `chat.html` `block title`
- [x] Full-width app surface; the transcript owns the scroll and the page itself never scrolls — `.cloud-chat-shell`, `container--full`, `.chat-page-body`
- [x] Thread header shown inside a conversation, hidden on the empty state — `#chat-thread-header`, `setThreadTitle`
- [x] Thread title, falling back to "Untitled chat" — `#chat-thread-title`, `setThreadTitle`
- [x] Agent badge naming who answers (default agent: neutral glyph and instance name; own agent: accent and monogram) — `#chat-thread-agent`, `_syncAgentIdentity` (default agent shows the instance name)
- [x] Artifact-bound conversation badge "About this artifact", tooltip "This conversation answers from the artifact's own instructions" — `_syncAgentIdentity`, `ARTIFACT_BOUND_AGENT_LABEL`
- [x] Shared-agent meta line (owner, "via" groups, "About" link); hidden for own agents — `#chat-thread-agent-meta`, `_paintSharedAgentLine` (React: the line links "N tools aren't available to you" to the agent's About page from `GET /api/v1/agents/{id}` `tools_unavailable`; audit row U19)
- [x] Narrow-width "More actions" menu holding the header actions (Session files, Copy transcript, Rename topic, Mark done, Agent settings, Agent panel) — `_ensureThreadMoreMenu`, `_syncThreadMoreVisibility` (decided: Open as a separate chat removed, its chat turned read-only after the first answer; React: the ⋯ menu holds them at every width except Session files, which is the header Files button, and Agent panel, which is the panel toggle last on the right; Agent settings links to `/me/artifact-updates`)
- [x] Toast region (polite live region, auto-dismiss, kinds ok/info/warn/error) — `#chat-toasts`, `showToast` (shell Toaster via `patterns/toast`)
- [x] Status line, empty while connected (no "Connected" pill) — `#chat-status`, `setStatus`
- [x] Web journey timings (chat_load, chat_new, chat_open, chat_first_token) posted to `/api/telemetry/web-journeys` when enabled — `_journeyStart`, `_journeyFlush`, `data-web-journey-metrics` (React: `journeys.ts`; enabled by the `web_journey_metrics` bootstrap flag)

### Deep link and restore

- [x] `/chat?session=<id>` opens that conversation once on boot — `_restoreInitialSessionEarly`, `_maybeOpenInitialSession`, `data-initial-session`
- [x] URL follows the open conversation (`?session=`), cleared on a new chat — `_syncSessionUrl`
- [x] Forbidden deep link: toast "You do not have access to that conversation." and status "You do not have access to chat — ask an administrator to grant it." — `_renderAccessDeniedRestore`
- [x] Embedded fallback toast "That conversation isn't available to you, so this is your conversation with the agent instead." — `_renderRestoreFailure` (React: in an embedded pane with `?agent=`, the next message starts a conversation with that agent)
- [x] Status "Conversation could not be opened." and toast "That conversation could not be opened." — `_renderRestoreFailure`
- [x] A failed first open is not shown: it keeps retrying quietly like a dropped connection; a refused ticket goes to sign-in, the access copy or "could not be opened" — `refuse`, `rest`

### History load

- [x] History from `GET /api/chat/sessions/{id}/messages` on open — `loadAndRenderHistory`
- [x] Loading skeleton while history loads — `_paintHistoryLoading`, `_clearHistoryLoading`
- [x] Newest page first; older pages load on scroll-up — `_armOlderHistory`, `_loadOlderHistory`, `_prependRenderedMessages`
- [x] Note "Could not load earlier messages" with Retry — `_showOlderHistoryFailure`
- [x] Toast "Still couldn't load the earlier messages." after a failed retry — `_retryHistoryLoad`
- [x] History failure note with Retry; while a turn runs, "Earlier messages will load when this answer finishes." — `_renderHistoryLoadFailure`, `HISTORY_RETRY_WAIT`
- [x] Status "Could not load history: …" — `loadAndRenderHistory` (React: when a `full_refresh` reload fails)
- [x] Long histories render progressively; Cmd/Ctrl+F renders the rest first — `_scheduleProgressive`, `_flushProgressiveRender` (React: `useProgressive`)
- [x] Recently opened conversation repaints instantly from a snapshot and revalidates in the background — `_snapshots`, `_markRevalidating`, `_paintProvisional` (decided: React keeps the newest page in the query cache for every recently opened conversation, not only embedded agent panes; the transcript dims and is inert while it revalidates)
- [x] Idle prefetch of recent conversations and agents — `_startIdlePrefetch`, `_prefetchAgent` (decided: React prefetches the 8 most recent conversations' newest page; agent landing pages are not part of the React chat yet)
- [x] History reconciled after the REST-fetch-to-socket-attach gap — `reconcileHistory`, `_historyRecheckPending`
- [x] A row delivered twice (REST and replay) is drawn once — `renderMessage` (id guard) (React: by `turn_id`, and history keeps the live answer's key)
- [x] Opens scrolled to the latest message — `scrollToLatestMessage`

### Message rendering

- [x] User and assistant bubbles with avatars (user initial, agent avatar) — `createMessageShell`, `_paintMessageAvatars`
- [x] Segments of one answer after a tool call carry no second avatar — `renderMessage` (React: one bubble per answer, so one avatar)
- [x] Timestamp on each message — `formatTime`, `createMessageShell`
- [x] Assistant text as sanitized Markdown — `renderMarkdownSafe`, `renderAnswerMarkdown`, `components/markdown_safe.js`
- [x] Code blocks highlighted, "Copy code" button, toasts "Code copied" / "Couldn't copy code" — `enhanceCodeBlocks` (decided: the design-system fence copy button confirms in place; no toast)
- [x] Tables: sortable headers (click, Enter, Space; `aria-sort`), horizontal scroll cue — `enhanceTables`, `_sortTableByColumn`
- [x] Mermaid fences drawn as diagrams, re-drawn on theme change — `renderMermaidBlocks`, `rerenderMermaidForTheme`
- [x] Diagram toolbar: Expand (lightbox, Close, Escape), Copy source ("Copied"), SVG download — `_buildMermaidFigure`, `openMermaidLightbox`, `downloadMermaidSvg` (decided: design-system diagram toolbar — Fullscreen with Escape, Copy code, Download SVG)
- [x] Undrawable diagram: "This diagram could not be drawn; its source is below." — `renderMermaidBlocks` (decided: the design system shows the source with "Try again")
- [x] ` ```svg ` fence holding one SVG document renders as the chart — `svgFenceDocument`
- [x] A raw inline SVG document (an XML prolog, doctype or comments may lead) standing alone in its block of an answer renders as the chart, sanitized and sized responsively like a ` ```svg ` fence; one still streaming or sharing its block with prose stays as text, and plans, tool output and user messages never draw it — marked HTML passthrough + `AgnesMarkdown.render`, `makeResponsiveSvg` (React: `fenceRawSvg` turns it into an `svg` fence before parsing; ported, TEAG-1358)
- [x] Flint fences: Jinja has no renderer and shows them as code — none (decided: React renders flint through the design system, D13)
- [x] `sources`, `next_actions` and `run_report` fences removed from the visible text — `stripSourcesFence`, `stripNextActionsFence`, `stripRunReportFence`
- [x] Long message collapses with "Show more" / "Show less" — `maybeMakeCollapsible`
- [x] Copy message button, toasts "Answer copied" / "Couldn't copy to clipboard" — `attachMessageActions` (React: design-system `AnswerActions` copies; "Message copied" from `onCopy` once the copy succeeded, "Couldn't copy to clipboard" from `onCopyError`, design 17.1.0, TEAG-1078)
- [x] "Ask the same question again" on the latest answer — `attachMessageActions`, `_markLatestAssistant` (decided, TEAG-3236: removed; the person sends the question again)
- [x] Feedback "Good answer" / "Bad answer"; bad opens "What was wrong? (optional)" sent on Enter — `buildFeedbackControls` (design-system `AnswerActions`). The React chat opens the "What was wrong?" card instead (`QuickFeedbackCard`: reasons, comment, report to the admins, Send and fix the answer); the classic look keeps the comment box
- [x] Feedback errors "Couldn't send feedback." / "Feedback needs the Postgres app-state backend." — `submitFeedback`
- [x] Interrupted answer rows show the outcome ("This answer was interrupted — ask again if you still need it", "Not answered" with a Send again button that resends the unanswered message, "Stopped") — `_isInterruptedRow`, `_interruptedReason`, `TURN_OUTCOME_COPY` (React: history notes, plus the outcome copy from `turn_state` frames and the turn watcher)
- [x] An answer stopped so a message sent meanwhile is answered with it (`turn_merged`, switch `chat_merge_follow_ups`) disappears before the merged answer streams — `_dropUnfinishedAnswer` (React: `turn_merged` in `transcriptReducer.ts`)
- [x] Rewritten user message offers "Show original text" — `_originalTextDisclosure` (React: `userBlocks.ts` parses the attached-artifact, run, upload and selection blocks into chips, a quote and the question)

### Tool steps

- [x] One step per tool call with a human label, running state and elapsed seconds when slow — `renderToolCallStart`, `renderToolCallEnd`, `_toolLabel`
- [x] Consecutive steps grouped under one summary line ("Steps: …", "Working: …") — `_buildToolGroup`, `_updateToolGroupSummary`, island `transcript-items/RunGroup.tsx`
- [x] Group failure line "Some of these steps didn't work…" / "These steps didn't work…" — `RunGroup.tsx`
- [x] Finished steps collapse to their header at turn end — `_collapseFinishedToolCalls`
- [x] Expanded step shows arguments (JSON or code), secrets and auth headers masked — `_argsPanels`, `_maskSecretHeaders` (partial: no "Show all (N chars)" cap yet) (React: Command / SQL / Args panels)
- [x] Long argument "Show all (N chars)" — `_jsonPanel`
- [x] Result preview as table or console table, "Show full result", "Raw JSON (all N rows)", "Show less" — `_renderToolResultPreview`, `_coerceToTablePreview`, `_renderConsoleTableResult`
- [x] Failed step shows the error on its header, raw payload behind the expander — `_buildToolCard`, `_plainStepError`, `_looksLikeToolError`
- [x] Semantic validation notice on a query result — `_appendSemanticValidationNotice`
- [x] "Connect {source}" action on a not-connected tool error — `_addConnectAction`, `_notConnectedTarget`
- [x] Definition lookup step links "Open your organization's definitions" — `_buildToolCard`, `_definitionLookupLabel`
- [x] Steps from history replay with their persisted outcome — `renderMessage`, `_groupConsecutiveToolCards`
- [x] Cancelled/interrupted markers in history render no empty step — `renderMessage`

### Streaming and activity

- [x] Streaming tokens rendered as safe partial Markdown (open table head held back) — `appendToken`, `_streamingSafeText`, `_withholdOpenTableHead`
- [x] Finished blocks sealed and rendered once (`data-stream-block-sealing`) — `_sealStreamingSegment`, `_streamSealingEnabled`
- [x] Text after a tool call starts below the step — `_sealStreamingSegment`
- [x] Answer finalized on `assistant_message` — `finalizeAssistantMessage`
- [x] Thinking indicator: "Getting the agent ready…", "Thinking…", "{tool}…", "Compacting the conversation…" — `showThinkingPlaceholder`, `_ACTIVITY_LABELS`, `noteActivityHint`
- [x] Indicator lasts the whole turn, derived from one turn-in-flight state — `setTurnInFlight`, `syncActivityIndicator`
- [x] `attachment_progress` frame shows a warning note — `handleFrame`
- [x] Auto-scroll follows the stream at the bottom and stops when the reader scrolls up — `maybeScrollToBottom`, `onMessagesScroll`, `stopFollowingStream`
- [x] "Jump to latest" button — `#chat-jump-latest`, `syncJumpToLatest`
- [x] A card waiting on the reader is scrolled into view — `revealWaitingCard` (React: `DecisionView`)

### WebSocket

- [x] Ticket from `POST /api/chat/sessions/{id}/ticket`, then connect — `openSession`
- [x] Composer focus prewarms the session — `prewarmSession`
- [x] Heartbeat ping every 20 s; stalled socket dropped after 45 s (90 s unconfirmed); idle pongs during a turn drop it — `_armWsHeartbeat`
- [x] Replay by `seq` with duplicate frames dropped; approval and question frames exempt — `handleFrame`, `lastSeenSeqByChat`, `REPLAYABLE_FRAME_TYPES`
- [x] `full_refresh` reloads history and redraws unsent messages — `handleFrame`
- [x] Silent background reconnect, exponential backoff, 3 attempts (2 minutes after a restart notice, see below), then it keeps trying quietly every 15 s doubling to 1 min (not while the tab is hidden) and at once when the tab becomes visible or gets focus, the browser comes back online or the page is shown again; no failure copy and no Reload. Only a refused ticket stops it: 401 goes to sign-in, 403 shows the access copy, 404 says the conversation could not be opened — `rest`, `wake`, `refuse`
- [x] After a `server_restarting` error frame, reconnect keeps retrying with backoff (1 s doubling to 10 s) for 2 minutes, then waits for the server to answer `/api/version` (`waitForServer`) and retries for another 2 minutes before it keeps trying quietly as above; a quiesce that started as a proxy-reported upgrade (`server_upgrading`) waits the same way, even once a turn-cleanup close takes over its reason, while a wrong-server or quiescing-turn retry keeps its two minutes. An info notice "<brand> is restarting…" shows meanwhile, only while an answer is running or a message is waiting to go out (`answerUnderway`; an idle restart adds nothing), and goes away as soon as the server answers again (a new ticket, `serverBack`, even if the agent is not ready yet) or on `ready` / `runner_ready`, or turns into "<brand> has been updated… reload" with Reload when a new version is announced meanwhile (only the chat page claims the announcement, so the global update toast does not show; it comes back when that conversation is left or the page closes; an embedded chat such as a data app's Ask panel leaves the toast and its notices as they were) (no Retry: the crash-respawn path redelivers the pending question itself) — `scheduleRestartReconnect`, `outlastOutage`, `RESTARTING_NOTICE_ID`, `claimNewVersion`
- [x] Close 4404: reconnects with a fresh ticket, which answers 404 when the conversation is really gone. Close 4409: no retry and no failure copy, the error frame before it says why — `closeAction`
- [x] Close 4512: no retry, undelivered messages restored — `WS_CLOSE_SHUTTING_DOWN`
- [x] Close 1013 quiesce: "Finishing the interrupted answer…" / "Reconnecting to the server that runs this conversation…" (a proxy-reported upgrade or a network outage shows nothing), retried, then it keeps trying quietly — `scheduleQuiesce`, `rest`, `QUIESCE_COPY`
- [x] Close 1000: no reconnect — `wsCloseAction`
- [x] `ready` / `runner_ready` clear the status and correct the guessed turn state — `handleFrame`
- [x] `session_plugins_changed`: read-only conversation, composer paused, warning, no reconnect — `_markSessionReadOnly`, `_requireResumableSession`
- [x] `session_plugins_unverifiable`: conversation paused, not read-only; a short notice (`PLUGINS_UNVERIFIABLE_NOTICE`) whose Details carry the server's reason and who can fix it (`pluginCheckDetail`), offering Continue without plugins (only when the frame's `actions` lists it; an agent paused for its deactivated owner offers only Retry) and Retry, both reconnect — `holdForPluginCheck`, `pluginCheck`; a deleted agent is refused with `agent_deleted` instead, read-only — `READ_ONLY_COPY`
- [x] `agent_access` error: "You no longer have access to this agent, so it cannot answer here.", no reconnect — `handleFrame`, `_agentAccessRevoked`
- [x] 401: "Your session expired — taking you to sign in…", then `/login?next=` — `handleExpiredSession`
- [x] 403: view-as read-only copy, "This agent is paused.", "This agent is paused: its owner's account is deactivated.", no chat access — `handleExpiredSession`
- [x] Turn status watcher: polls the turn while the socket is down and settles its outcome, with no notice while it cannot confirm the turn (the old "This answer may still be running" / "Cannot confirm whether this answer is still running" lines are dropped on purpose); only after two minutes online with no answer does one info line say "Still waiting for the agent. Your message is saved, and the answer will show up here.", cleared when the turn runs or the socket is ready — `createTurnStatusWatcher`, `_applyWatchedTurnState` (React: `turnWatcher.ts`)
- [x] Watcher resumes when the tab becomes visible — `_turnWatcher.visibilityChanged`
- [x] A message sent while the conversation is not connected waits as "Sending…" alone (no thinking line under it, no "Running" in the header and no working beam on the composer, which keeps Stop; a message queued behind a running answer says "Waiting" only once it is out, keeps it after a reload, and the thinking line stays under the message being answered) and goes out by itself as soon as the agent is ready (the stream retries every few seconds and at once on focus, online or a ready frame; the server dedupes by `client_msg_id`). A held message saved in the browser stays on screen and keeps trying while the conversation cannot load its earlier messages, and an agent conversation opened during an outage keeps looking itself up until Agnes is back. The composer is never locked by the connection state. Stop takes a held message back as unsent (Retry and Discard on its bubble, its text offered back to an empty message box), with no cancel request. Only after two minutes of trying while the browser is online and the server answers (time offline, during a server restart or upgrade, and a sleep gap do not count) is it marked unsent with Retry: "Couldn’t reach the agent for two minutes, so your message wasn’t sent. Use Retry to try again."; a socket that drops while the frame is written says "The connection dropped before your message went out. Use Retry to send it again." — `send` (outbox), `isQueued`, `SEND_FAILURE_COPY`

### Send

- [x] Enter sends, Shift+Enter adds a line — `#chat-input` keydown
- [x] Composer grows with its text — `autosizeComposer`
- [x] Placeholder "Ask a question…" (admin setup: "Ask how to get {brand} set up…") — `#chat-input`
- [x] `user_msg` carries `client_msg_id`; message echoed immediately — `submitUserMessage`, `_newSubmitId`
- [x] First send on the empty state creates the conversation — `newChat`, `ensureWsReady`
- [x] Session-create errors in readable copy — `chatErrorCopy`, `startNewChatFromGesture`
- [x] `user_message_ack` settles the message — `_stampSubmittedMessage`, `_settlePendingSubmit`
- [x] `user_message_nack` handled — `_handleUserMessageNack`
- [x] Undelivered message marked "Not sent" with Resend and Discard — `_markUnsent`, `_resendUnsentSubmit`, `_discardUnsentSubmit`
- [x] Notices "Your last message did not reach Agnes…" / "Your message was saved, but {brand} did not receive it…" — `SAY.undeliveredSubmit`, `SAY.undeliveredSubmitPersisted`
- [x] Undelivered text restored into the composer — `_restoreUndeliveredSubmits`
- [x] Pending messages survive a reload and are reconciled with the rows — `_persistPendingSubmits`, `_reconcilePendingSubmitsAfterReload`, `_redrawUnsentSubmits` (React: `pendingSubmits.ts`, kept in `localStorage` so they also survive closing the tab, and cleared on Log out (`forgetPending`); a plain text message (no files, artifacts, selection or reply) that was still waiting, under a day old, is sent again by itself after the reload, deduped by `client_msg_id`; an older one, one with attachments or context, or one already marked unsent, shows as unsent with Retry and Discard; a tab drops a resumed message from its outbox when another tab stops it or it is answered there (`storage` event, `stream.drop`); the restore check is retried every 10 s while the server cannot be reached; records an older build kept in `sessionStorage` are moved over on first read)
- [x] Failed submit: "Your question is back in the box." — `_submitFailureNotice` (React: a notice with "Try again")
- [x] Refused artifact or selection submit returns text and chips to the composer — `_takeBackRefusedArtifacts`, `_restoreRefusedSubmit` (React: text comes back on an undelivered submit, uploads and artifacts come back on a session-create failure, a nack, an `artifact_*` error or an undelivered submit; selection chips are slice 4)
- [x] Draft and attachments kept across a sign-in redirect — `_stashDraftForSignIn` (React: draft text, ready uploads and artifact chips under the Jinja key `agnes-chat-draft:<id>`; an upload still in flight cannot survive)
- [x] Paused agent blocks sending, placeholder "This agent is paused" — `_paintPausedComposer`, `_agentPaused`
- [x] Up/Down recall this chat's sent messages (Up at caret start or while browsing; Down back to the draft) — `#chat-input` keydown, `_promptHistory`
- [x] Composer draft saved per conversation and moved to a new conversation — `_saveComposerDraft`, `_moveComposerDraft`, `_switchComposerDraft`, `_claimComposerDraft`
- [x] Escape blurs the composer; then N starts a new chat and / focuses the composer — `_shortcutContextAllows`, document keydown

### Stop

- [x] Send button turns into Stop while a turn runs — `#cancel-btn`, `setTurnInFlight`
- [x] Stop over the socket (`cancel`) or `POST …/turns/cancel` for a durable turn, with fallback — `requestStop`, `chooseStopTransport`, `_sendSocketCancel`, `_stopRunningTurnOverHttp` (socket cancel; POST fallback after 5 s or on no_runner/turn_changed)
- [x] Stop progress: "Stop requested — waiting for confirmation", "Stopped", "Stopped — the answer had already finished", "Stop not confirmed — the answer may still be running", "Stop sent — reload to see where the answer ended", "Nothing is running to stop" — `createStopLine`, `STOP_COPY` (React: "Could not check whether Stop is available" does not apply: Stop always tries the socket, then HTTP)
- [x] Stop confirmation polled — `_pollStopConfirmation`
- [x] "Could not send Stop — try again" — `requestStop`
- [x] `cancelled` frame: "This answer was stopped." — `handleFrame`

### Notes, errors, banners

- [x] System notes with tone (info, warn, error), optional action button and "Technical details" — `renderSystemNote`, island `transcript-items/Notice.tsx`
- [x] Error copy by kind: conversation cap, monthly budget, sender throttle, model busy, workspace restarting, run budget, rate limited (with retry-after), turn paused, no access, view-as read-only, server fault — `chatErrorCopy`, `chatErrorTone`, `chatErrorDetail`, `SAY`
- [x] Continue button on a resumable `human_input_timeout` / `turn_paused` stop — `handleFrame` (`canResume`)
- [x] An earlier "pick up" action is retired once a new message lands — `_retireNoteAction`
- [x] `confirmation_required`: "Stopped early: this turn hit its tool-call budget (N). Send a message to continue where it left off." and status "Tool budget reached." — `handleFrame` (React: `frameLine` sets the status line; audit row U20)
- [x] `done`: conversation added to the history list if missing; files drawer told the turn ended — `handleFrame` (`agnes:turn-end`) (React: refreshes the conversation list query and dispatches `agnes:turn-end`)
- [x] `session_renamed` updates the header title and the history row live — `applySessionRename` (header only; the history list is slice 6)
- [x] Passthrough tools warning "Passthrough tools, checked at run start", dismissible — `#chat-tools-note`, `_renderToolsNote`, `_rememberToolsNoteDismissed` (React: only for an agent with `tools_scope: selected`, without write-policy reasons, dismissal remembered per agent and set of problems)

## Slice 2 — composer extras

No @mentions or mode chips exist on the Jinja page.

### Slash menu

- [x] "/" in an empty composer opens the skills and commands menu (`/api/chat/skills`) — `openSlashMenu`, `_fetchSlashItems`
- [x] Rows show `/name`, description and source — `_renderSlashMenuResults`
- [x] Filters as you type; empty states "No skill or command matches "/x"" / "No skills or commands available." — `_renderSlashMenuResults`
- [x] Up/Down move, Enter/Tab pick, Escape closes — `#chat-input` keydown
- [x] Menu closes when the text is no longer a command — `_onSlashInputChanged`, `_trackSlashSession`
- [x] "add/enable/install {package}" handled as a command — `chat_onboarding.js` `maybeHandleAddCommand` (decided: the match runs before the model sees the message and the exchange is a local, unsaved pair of messages; the reply links to `/library?stack=in_stack`)

### "+" menu and upload dialogs

- [x] "+" button "Upload a file" opens the menu — `#chat-plus-btn`, `#chat-plus-menu` (decided: the design-system trigger is named "Add to message"; Artifact shows when `GET /api/artifacts` answers)
- [x] Menu items, one line with an icon, in two groups: Upload files (direct file picker, routed like a drop), From another chat, Artifact (when artifacts are on) | Spreadsheet to query, Skill, agent or plugin, Connections (when connections are on) — `#chat-plus-menu` (changed 2026-11: grouped one-line items; Data file + Image / Document merged into Upload files)
- [x] Menu keyboard: Up/Down, Enter/Space, Escape — plus-menu keydown
- [x] Dialogs close on ✕, Cancel/Close and Escape — generic dialog helpers, `data-close-upload`
- [x] Data file dialog: description, "only available in this conversation" note, drop zone (click, Enter, drop), CSV/Parquet/Excel, 20 MB, chosen file name — `#chat-upload-data-overlay`
- [x] Spreadsheet to query ("Add a spreadsheet to query"): "Query it like a table" (ticked by default) and optional "Table name"; Upload disabled until a file is chosen; error line — `#chat-data-register`, `#chat-data-table-name`, `#chat-data-submit`
- [x] Store dialog: type tiles Skill / Agent / Plugin, ZIP or `.skill` drop zone, 50 MB, link to the full upload page — `#chat-upload-store-overlay`
- [x] Store options: "Save to your Library" (locked on; named after where it lands, Plugins when that destination is on), "Add to my agents", "Share with everyone in the organization"; "Save to Library" button (same naming); error line — `#chat-store-library`, `#chat-store-stack`, `#chat-store-share`, `#chat-store-submit`
- [x] Image / document dialog with instance accept list and hint, 20 MB — `#chat-upload-media-overlay` (accept list and hint arrive as the `chat_media_upload` bootstrap field; since 2026-11 the + menu uploads directly with that accept list, and the dialog only opens from an older Home handoff)
- [x] Previous uploads dialog: "Loading…", empty copy, rows "Use here" / "Already here" / "Attaching…", error — `#chat-upload-existing-overlay`
- [x] Artifact picker: search by title or owner or paste a link, "Loading…", empty copy, rows Attach / Attached, "Attach the pasted link", Enter attaches a pasted link — `#chat-artifact-overlay`, `chat_artifact_picker.js`
- [x] Artifact picker limits: "That artifact is already attached.", "At most 5 artifacts per message — remove one first." — chat.js dialog 5

### Attachments

- [x] Paste files or screenshots into the composer (screenshots named with a timestamp) — `ChatAttachments` `_onPaste` (the composer only, not the whole page)
- [x] Drag and drop a file onto the page — `ChatAttachments` `_onDrop`
- [x] Attachment chips with upload progress and "Remove {name}" — `#chat-attachments`, `ChatAttachments`
- [x] Limits: "Up to N attachments per message.", "{file} is over the 20 MB attachment limit.", "Too large — max 20 MB per attachment." — `ChatAttachments`
- [x] Upload failure toast "{file}: …" / "{file}: upload failed." — `ChatAttachments` (decided: a delivery warning from the server is a toast at upload time, not a note under the chip)
- [x] Attachments carried into a newly created conversation; "Attachments from the previous conversation were left behind." — `_carryUploadsToChat`, `_uploadIdsToCarry`
- [x] Sent user message shows its upload chips — `_uploadChipsNode`
- [x] Attached artifact chips (title · vN) in the composer and on the sent message — `#chat-artifact-chips`, `_artifactChipsNode`, `_decorateArtifactChips`

### Context chips

- [x] Selection from the docked artifact: label Selected / Picked / Region, text, "Show all" / "Show less", "Remove the selection", chart images — `#chat-artifact-selection`, `artifact_selection_panel.js` (React: `ContextChip` in the composer, staged by the artifact dock's Text / Pick / Region modes through `useComposerContext().setSelection`)
- [x] Sent message shows the selection as a quote above the question — `_decorateSelectionQuote`, `grounded_selection.js`
- [x] Run reference chip "About: {headline}" with "Remove the reference to this run" — `#chat-run-reply`, `_createRunCards` (composer side done: chip, remove and `reply_to_run_id` on `user_msg` through `useComposerContext().setRun`; the run cards' "Ask about this" sets it, slice 4d)
- [x] Sent message about a scheduled run shows its run context — `grounded_selection.js` `splitRunContext`
- [x] Composer reach line under the hero — `#chat-composer-reach`, `_renderAgentHero` (slice 6: over the composer while the agent cannot reach its data or a connection needs signing in)

### Memory

- [x] "Chat without memory" toggle for a new chat (pressed state, title "This chat won't use memory — click to use it") — `#chat-memory-toggle`, `_syncMemoryControl`
- [x] "Memory off" chip in the composer — `#chat-memory-chip`
- [x] Hint "This chat won't use your saved notes or suggest new ones." / "Using your N saved notes." — `#chat-memory-hint`
- [x] "Memory off" label in the thread header — `#chat-thread-memory`
- [x] Reopened conversation adopts its stored memory choice — `_adoptSessionMemoryChoice`, `_settleMemoryChoice`

### Suggested actions and agent picker

- [x] "Suggested actions" under an answer; a click sends it (a suggestion with blanks, or the pencil's "Edit before asking", fills the composer instead), held while the answer streams — `renderNextActions`, `_holdComposer`, `_releaseComposer` (decided: chips disabled while the answer streams instead of a composer lock; the composer reconnect hold is the PromptInput busy state)
- [x] Accepting a suggestion is recorded on send — `_recordNextActionAccept` (decided: recorded when the send is handed to the session, not after the socket confirms)
- [x] Agent picker: the hero identity is a button opening a listbox — `#chat-agent-select-btn`, `_renderAgentSelectMenu` (shown above the composer on the new-chat state until the slice 6 hero takes it; a single agent renders as static identity)
- [x] "Filter agents" input — `#chat-agent-select-filter` (decided: always shown, it carries the typed search)
- [x] Groups "Your agents" / "Shared with you", ranked by recent use; "No agent matches that." — `_rankByRecency`, `_rankedSharedAgents`
- [x] Picker keyboard: Up/Down, Home/End, Tab, type-ahead, Escape — `_onAgentListKey` (decided: DS listbox keyboard — typing goes to the filter instead of type-ahead; Tab leaves the popover)
- [x] "Manage agents" link — `chat-agent-select-menu`
- [x] Picking an agent changes who answers the next new chat — `_selectedAgent`, `_pendingPickChangesAgent`
- [x] "Agent unavailable or you lack access." — `#chat-agent-refusal`, `_setAgentRefusal`
- [x] Agent start errors in readable copy — `_agentStartMessage`

## Slice 3 — approvals and questions

### Approvals

- [x] Approval card in the decision panel: "Run this command?", "Allow {brand} to use “{tool}”?", "Allow {brand} to continue?" — `renderApprovalRequest`, `_askApprovalViaDecisionIsland`, island `decision-panel/ApprovalPanel.tsx` (decided: the design-system `ToolCallApproval` card sits in the answer at the step that asked, scrolled into view, instead of a panel docked over the composer; the composer reads "Pick an option above…")
- [x] Plan approval "Start working from this plan?" with the plan rendered — `renderApprovalRequest`, `_approvalObject`
- [x] Allow / Deny buttons; publish kind uses "Don't publish" and "This can't be undone." — `_approvalButtons`, `ApprovalPanel.tsx` (React: `approvalButtons` labels and danger table from `approval_preview.js`)
- [x] Artifact write preview: "Post a comment", "Reply to a comment", "Publish a new version", page preview, live-data and design-system facts — `components/approval_preview.js`, `_approvalPagePreview` (React: `approvalPreview.ts` / `ApprovalPreviewBody`; an action's HTML body is a sandboxed, CSP-locked page preview)
- [x] Facts list and "Details" with the command text — `_approvalFacts`, `_approvalDetails`, `_approvalArgFacts`
- [x] Deck shown inside the approval — `ApprovalPanel.tsx` (decided: the Jinja approval code draws no deck; a deck reaches an approval only as an action's HTML body, shown as the page preview)
- [x] The step waiting on the approval is marked waiting — `_markIslandStepWaiting`
- [x] Resolved card collapses to a record: You allowed, You declined, Timed out, Unattended, Stopped — `resolveApprovalCard`, `_collapseApprovalCard`, `ApprovalRecord.tsx` (React: the island's words — You allowed, You declined, No answer in time, Not answered, Nobody could answer)
- [x] Step header keeps the decision: "approved by you", "denied by you", "approval timed out", "denied — nobody could answer" — `_stampToolCardApproval`, `_TOOL_APPROVAL_LABELS`
- [x] Answer while offline: "Not connected — reconnecting. Try the approval again in a moment." — `renderApprovalRequest`, `_settleApprovalViaDecisionIsland`
- [x] Re-sent request after reconnect redraws the card once, keyed by `request_id` — `REPLAYABLE_FRAME_TYPES`, `renderApprovalRequest`

### Questions

- [x] AskUserQuestion card in the decision panel; no separate tool step for it — `renderQuestionRequest`, `_askViaQuestionIsland`, `QuestionPanel.tsx` (decided: the design-system `QuestionBlock` sits in the answer, scrolled into view; the composer reads "Pick an answer above…")
- [x] Single and multiple choice ("Select all that apply"), "Other" with "Type your own answer…" — `QuestionPanel.tsx`
- [x] Several questions in one card, "Show questions" / "Hide questions" — `QuestionPanel.tsx` (decided: the design-system block steps through the questions, "1 of N" with Back/Next, instead of a Show/Hide toggle; confirmed by Evgeniia, 2026-11-02, U37)
- [x] Submit and Dismiss — `QuestionPanel.tsx`, `_settleViaQuestionIsland` (React: answering, or the close button to dismiss)
- [x] Resolved record: Answered, Dismissed, No answer in time, Closed, Nobody could answer — `resolveQuestionCard`, `QuestionRecord.tsx` (React: `AnswerSummary` with the island's words — Skipped, Timed out, Not answered, Nobody could answer)
- [x] Refused answer reopens the card — `reopenQuestionCard`
- [x] Answer while offline: "Not connected — reconnecting. Try answering again in a moment." — `renderQuestionRequest`
- [x] Panel cleared on new chat or switch — `_clearQuestionIsland`
- [x] Agent question in the transcript: "Waiting for your answer…" states, "Your answer", "Send answer", expired, withdrawn, answered — `_pushQuestionCard`, `_renderQuestionCard`, `_questionStatusText`
- [x] Agent question errors: "Write your answer first.", "That answer is too long. Shorten it.", "That question is no longer available." — `_questionSubmit`

### Standing instructions

- [x] Change made by the agent shown inline with Edit and Undo — `_showStandingChanges`, `_renderStandingEvent`
- [x] Edit with "Instruction text", Save, Cancel — `_standingEdit`, `_standingSaveEdit`, `_standingCancelEdit`
- [x] Outcomes and errors: "Saved.", "Undone", "Standing instructions are switched off.", "That instruction no longer exists.", "That change was already undone.", "Write the instruction first.", length limits — `_standingUndo`, `_standingFailure` (the Jinja page shows no "Saved." line for standing instructions; React matches it)

### Memory notes

- [x] "Saved automatically" notice — `_showAutoNoted` (React: on the empty state, from `user_memory.auto_noted` in the chat bootstrap)
- [x] Note line under the answer: Remembered, Edit, Dismiss, Undo, "See all notes" — `_renderUserNote`, `_userNoteControls`
- [x] Choices "Save for me", "Remember for next time", "Remember for everyone", "Suggest for everyone", "Replace", "Update what I remember" — `_userNoteChoiceButtons`, `_userNoteSave`, `_userNoteSuggest` ("Remember for next time", "Remember for everyone" and "Update what I remember" are headings in Jinja and in React)
- [x] Edit with "Note text", Save, Cancel — `_userNoteEdit`, `_userNoteSaveEdit`, `_userNoteCancel`
- [x] Warnings: note contains an email or phone number; note reads like an instruction — `_appendUserNoteFlags`
- [x] Outcomes: "Saved. Applies from your next conversation.", "Updated…", "Suggested for everyone…", "Dismissed.", "Undone. Your earlier note applies again." — `_settleUserNote`
- [x] Errors: "Couldn't save this note…", "Couldn't dismiss…", "Couldn't undo…", "Only the note's owner can change it.", "Checking this note…" — `_failUserNote`, `_userNoteWrite`
- [x] Notes reload with the conversation — `_renderReloadedUserNotes`
- [x] Pending dismissals flushed when the page hides — `_userNoteBeaconDismissals`

## Slice 4 — side panels

### Artifact dock and Discuss conversation

- [x] "Discussing: {title} vN" line with comment label — `#chat-subject`, `_syncSubjectLine`
- [x] "Show beside chat" opens the artifact dock — `#chat-subject-dock`, `_showBesideChat`, `_showBesideChatButton` (decided: hiding the dock and showing it again mints a fresh embed code instead of keeping the hidden frame alive)
- [x] Dock: title, "Hide the artifact", sandboxed frame — `#chat-artifact-dock`, `artifact_dock.js`
- [x] Dock select mode Off / Text / Pick / Region — `#chat-artifact-dock-mode` (decided: a design-system segmented control; the dock docks beside the transcript in a resizable pane and a phone gets the overlay sheet)
- [x] Dock status copy: turned off, version gone, not on this instance, signed-in session only, no access, password-protected, no reader host, "Opening the document…", open failure — `artifact_dock.js`
- [x] Toast "This artifact cannot be shown beside the chat." — `_showBesideChat`
- [x] Dock follows a newly published version — `_adoptPublishedVersion`
- [x] "New conversation" for an artifact-bound chat — `#chat-subject-new`, `_startNewBoundArtifactConversation`
- [x] "Task proposed by the report author: …" — `#chat-action-note`, `_syncActionNote`
- [x] "Continue in a new chat" for a legacy companion conversation — `#chat-subject-legacy`, `_continueLegacyCompanionInNewChat` (decided: the copy opens inside the SPA by its session id, no full page reload)
- [x] Starter question chips for an empty Discuss conversation — `#chat-artifact-questions`, `_syncArtifactStarterChips`, `suggested_questions.js` (decided: design-system suggested prompts)
- [x] Prefill "Summarize this artifact and its key numbers." — `_prefillArtifactStarter`
- [x] Comment deep link prefills "Incorporate comment … into a new version…" (never sends) — `chat_fold_comment.js`, `_setFoldCommentNote` (decided: the comment text resolves while the session is created, so the composer fills once with the request and never shows the starter first)
- [x] Deep links `?artifact=`, `?ask=`, `?v=`, `?comment=`, `?action_preview=` / `?action=` — `_takeArtifactIdFromUrl`, `_takeArtifactAskFromUrl`, `_takeArtifactVersionFromUrl`, `_takeFoldCommentIdFromUrl`, `_takeActionPreviewFromUrl`
- [x] Companion closed: note with "Start a new conversation" — `_renderArtifactChatClosed` (decided: a notice above the composer, not a transcript row)
- [x] Artifact and action start errors — `_artifactStartMessage`, `_actionStartMessage`

### Artifacts strip and result cards

- [x] "Artifacts in this conversation:" strip with what happened to each, more toggle — `#chat-artifacts`, `_syncArtifactsStrip`, `_artifactRow` (decided: in the new look the strip is gone and the same rows are the Artifacts section of the Files side panel (on the Agents page, of the agent panel's Files tab); the current look keeps the strip)
- [x] Artifact result card: title, audience, version, lazy preview frame, open link — `_buildArtifactResultCard`, `_loadArtifactResultFrame`, island `transcript-items/ArtifactResult.tsx` (decided: absorbed into `ArtifactCard.tsx`; the island stays for the Jinja head until the flip; audience words come from the shared sharing vocabulary, D46: Private, Public link)
- [x] Undo (move to trash) and Restore, "Versions" link, "No longer available", "Moved to the trash" — `_undoArtifactCreate`, `_markArtifactResultGone`
- [x] Trash and restore errors — `_undoArtifactCreate`

### Session files

- [x] "Files" header button with count badge (hidden at zero; React new look: a Files toggle last on the right, counting artifacts and files, opens the Files side panel, `#chat-files-panel-open`; on the Agents page the agent panel's Files tab holds them instead) — `#chat-session-files`, `#chat-files-count` (decided: the header button replaces the ⋯ menu's Session files item, and the Files button sits in the thread header at every width)
- [x] Drawer "Session files" with description, Refresh, Close, Escape — `#chat-files-drawer` (React new look, decided: a popover from the header button instead of a drawer, since the side pane is for details only; filter past six entries; an Artifacts section above Files, each section hidden when empty and one line when both are, no Files section when the engine cannot list files; a file row keeps Download in its ⋮ menu only; Refresh becomes Retry on a failed load, since files reload after every answer; picking a file closes it and opens the preview; Escape closes it)
- [x] "Open a conversation first" toast — files drawer open (decided: the thread header, and so the button, exists only inside a conversation, so the case cannot occur)
- [x] Rows deliverables first; name opens preview; Download; "⋮" with Preview, Download, Open in Library, "Publish as artifact…" — files drawer row
- [x] Save to Library with "Saving to Library…" / "Saved to Library" pill, toast "Saved to your Library" — files drawer row
- [x] Empty "No files here yet — …", "Showing the most recent files only.", load error, engine sandbox note — `#chat-files-status`, `#chat-files-error`
- [x] Publish dialog: Title, Design system, Visibility, Cancel / Publish; "Published to your Artifacts"; errors — files drawer publish dialog (React: errors show inside the dialog)
- [x] Drawer opens by itself when a turn writes a deliverable — files drawer `agnes:turn-end` (decided: the Jinja page never opens the drawer; a deliverable lands as a chip on the answer and a deck opens its pane, both done here)
- [x] File preview modal with "Open file page" — `file_preview.js` (decided: no "Open file page" for chat files, the Jinja drawer passes no detail link either; text previews draw Markdown pipe tables as a grid, `splitMarkdownTables` + `ResultTable`, first 200 rows; audit row U21)
- [x] File chips under the answer: Download, Save to Library ("Saving…", "In Library ↗"), Preview — `__agnesAttachFileChipsToBubble` (React: history answers carry their files from the server; the chip names open the preview for any file type, Jinja previews decks only)

### Deck preview

- [x] Deck chip opens the deck pane — files drawer deck chip, island `deck-preview` (decided: reuses `DeckPreviewPane` as the `deck` side pane; "Show slide text" opens the file preview dialog)
- [x] Pane: slides, Previous / Next (← / →), Enlarge, Download, "Rendering slides…", errors with "Try again" — `DeckPreviewPane.tsx`

### Sources and citations

- [x] "Sources" chips under the answer; chips nothing ran on flagged with a tooltip, one shape per state (#5341) — `renderSourcesChips` (React: the design-system `SourceChip` `state="unverified"` marks each unverified chip instead of a separate "N unverified" triangle; the artifact chip's version, query and data-as-of ride its label after " · "; sources arrive on the assistant frame and in history; the row shows only when the answer names a source or an assumption, so an answer without sources shows no "none declared")
- [x] "Assumptions" chips with origin (from your question, definitions, data, the answer's own choice) — `_renderAssumptionChip` (decided: a collapsed row with the count and "N on own judgment" on the toggle, each assumption a bordered row with an origin badge)
- [x] "Answered from N documents in M collections you can access." — `renderFactsScopeLine` (decided: tallied from the answer's own graph_claims results, so history shows it too)
- [x] Artifact names in the answer linked — `_linkArtifactIds` (decided: the inline code span becomes a markdown link before rendering, outside fenced code)
- [x] Chip click opens the citation panel beside the answer; modified click navigates — `chat_citation_panel.js` `openCitationPanel` (React: a docked `citation` side pane; closing it returns focus to the chip, `useCitationPane`; audit row U11)
- [x] Citation panel states: "Loading…", "You cannot open this", "Could not load this" + "Try again", not found / more than one match, columns, "Open the full page", "Open in source", file preview — `chat_citation_panel.js`
- [x] Fact evidence preview: "Corrected by an admin…", "No readable evidence for this fact.", "Open in source" — `_renderFactClaimsPreview`

### Data-app preview

- [x] "App preview" split pane with frame and "Close preview" — `_ensurePreviewPane`, `renderDataAppPreview` (the `app` side pane; directives apply once per tool call from live frames, never on history; the preview tools' step rows are hidden)
- [x] Refresh and close driven by the agent — `refreshDataAppPreview`, `closeDataAppPreview`
- [x] "Preview unavailable." errors in the pane or inline — `_previewPaneError`, `_renderPreviewToolError`
- [x] Credentials block with "Password:" — `renderDataAppCredentials` (decided: a block under the answer drawn from the tool result, so it survives history)

### Copy transcript

- [x] "Copy transcript" copies the whole conversation, tool calls included, as Markdown — `#chat-copy-transcript`, `wireCopyTranscript`, `fetchTranscriptMarkdown` (verified; the lazy clipboard write that keeps Safari's click gesture was added)
- [x] Toasts "Transcript copied" / "Couldn't read this conversation" — `wireCopyTranscript`

### Agent panel, agent conversation, runs

- [x] "Agent panel" header button — `[data-agent-panel-toggle]`, `_syncAgentPanelButton` (header button opens and toggles the docked agent pane; shown only while `agent_panel` is on, as the island gate did, from the bootstrap `flags.guards.agent_panel`)
- [x] Title and agent badge open the panel — `_syncTitleOpener`, `_paintAgentPanelOpener` (decided: the agent badge opens the pane; the title is not a button because the PageHeader pattern takes a plain string, and the header button and the ⋯ menu entry cover it)
- [x] Docked agent panel: sections, "Close agent panel", "Loading the agent…", errors, "Open in the agent builder" — island `agent-panel` (its body, now `features/agent-panel/PanelBody.tsx`, is the `agent` side pane kind; "Agent settings" for a personal agent stays the Jinja link)
- [x] Agent conversation header and runs — `#agent-conv-header`, island `agent-conversation` (the thread header already carries the agent, topic menu and Files; the runs are placed in the transcript by time; decided: no History/topic switcher or Share here yet, they stay on /agents)
- [x] Switching agents in the embedded pane: the Agents page posts `agnes:open-agent-conversation` / `agnes:open-session` to the frame — `chat.js` message handler (decided: no frame; the Agents page renders the conversation inline (`ConversationPane` → `AgentChat` → `ChatPage`) and keeps the last four mounted)
- [x] Embedded pane handshake: the frame posts `agnes:agent-panel-ready` on load; the Agents page answers with `agnes:agent-context` (agent row, schedules, topics) and `agnes:agent-panel-state` {open} — island `agent-conversation`, removed (decided: no messages; the page hands the agent row, schedules, topics version and panel state to the inline conversation through `AgentConversationHost`)
- [x] Header actions reach the Agents page: `agnes:agent-panel` {open}, `agnes:run-details` {runId, inChat}, `agnes:agent-share`, `agnes:agent-look`, `agnes:agent-save-template`, `agnes:agent-duplicate`, `agnes:agent-delete` {agentId} — island `agent-conversation` (React: `AgentConversationHost` callbacks, `agentPageMenu`, `openAgentRunDetails`)
- [x] `agnes:agent-header-shown` {agentId} once the header shows the agent, so the Agents page lifts its "Opening the conversation" cover — `AgentConversation` (decided: dropped; the inline conversation gets the agent row with its first render, so there is no cover)
- [x] `agnes:history-painted` {chatId} after the first transcript paint, which releases the Agents page and history rail paint gates — `loadAndRenderHistory` (React: `useHistoryPaintedReport` calls the host's `onHistoryPainted`)
- [x] `agnes:agent-conversation-session` {agentId, sessionId, pinned} whenever the shown conversation or its pinned state changes (history pick, new chat, back to current, topic) — `AgentConversation` (React: `useSessionReport` calls the host's `onSession`, `shownSession`)
- [x] `agnes:agent-schedules-changed` {agentId} after a schedule proposal card is confirmed or declined, so the Agents page reloads that agent's schedules and the agents index — new in React, no Jinja counterpart (`schedule-proposals/actions.tsx` calls the host's `onSchedulesChanged`; `ConversationPane` checks the agent)
- [x] `agnes:agent-panel-focus` from the Agents page focuses the panel toggle after the panel closes — `AgentConversation` (React: when the closing panel leaves focus nowhere, `ConversationPane` focuses the shown conversation's `[data-agent-panel-toggle]`; `ChatLayout` keeps the conversation mounted across the phone width so the button survives a docked panel closing)
- [x] Rail refresh reaches the Agents page from the frame (`agnes:agent-conversations-updated` on the parent document, `railAgents.reload()` in the parent) — `chat.js` (React: `reloadRail` reloads the rails; an inline conversation also dispatches the event on its own document, and a framed chat still reaches a same-origin parent)
- [x] `agnes:prefetch` and `agnes:agent-list-shown` from the Agents page — `chat.js`, `AgentConversation` (decided: dropped; React already keeps recently opened conversations in the query cache, and the thread header no longer changes with the list's visibility, so `ConversationPane` stops sending both)
- [x] Run cards: Running, Run finished, "Stop run" with "Stop this run?", "Run again", "Ask about this", "Run details", "Show the runs" / "Hide the runs", "Files from this run" — `_createRunCards`, island `run-cards` (the `agent-conversation` RunCard, polled 20 s or 5 s while one works)
- [x] Run errors: "Could not start the run…", "Could not stop the run…", "Stopping runs is turned off on this instance…", "It already finished." — `_createRunCards`
- [x] `agnes:show-run` (event or parent frame message) opens that run — `_showRun` (React: the host's `showRun` request; a topic first opens the main conversation, then shows the run once its runs load: `useTopicFirstShowRun`)
- [x] Earlier conversation bar "Earlier conversation · read only" with "Back to current" — `#chat-readonly-bar`, `_publishAgentConversation`
- [x] Side panes (deck, agent panel, preview) share the layout track — `_syncAgentPanelTrack`, `_syncDeckPaneTrack` (one `useSidePane` track, one kind open at a time; decided, new look only (`useLookNext`; the current look keeps 42%): `ChatLayout` sizes the pane by kind, previews (artifact, deck, app) at half the chat area and details (citation, files, agent) at 400px, keeps a dragged width per kind for the session, lines the pane's first row up with the 56px thread header without a hairline, widens the conversation's side gutter to 24px while a pane is open, and below 1280px holds the rail in icon mode while a preview is open, the same `data-rail-hold` the agent builder uses)

## Slice 5 — voice

- [x] Sender email on messages from another participant — `renderMessage` (`msg-sender-attr`) (`MessageBubble` `author`, already in `UserMessage`)

### Voice

- [x] "Call {agent}" button when the agent takes calls — `#chat-call-btn`, `_syncCallButton`, `_callableAgent`
- [x] Call states: Calling…, On a call, Phone call connecting…, On a phone call, Call ended — `voice_call.js`
- [x] Controls: Hang up, Mute / Unmute, Open transcript, Close — `voice_call.js`
- [x] Ringback tone while connecting — `voice_call.js`
- [x] Error copy: line busy, no access to instructions, not configured, agent does not take calls, paused, owner deactivated, instructions unavailable or too long, Postgres needed, no chat access, agent gone, microphone blocked or missing, browser cannot call, gateway unavailable, ticket expired, refused, connection lost — `voice_call.js` `MESSAGES`
- [x] End reasons: time ran out, agent did not pick up, call dropped — `voice_call.js`
- [x] Ongoing call restored after a reload — `AgnesVoiceCall.restore()` (`useVoiceCall` fetches `/api/v1/voice/calls/current` on load)
- [x] Transcript refreshed after a call, live notes kept — `chat_voice_refresh.js` (decided: `reconcile` after the call ends or the turn finishes; Jinja's `data-live-note` has no producer and the React notices live outside the transcript)

## Slice 6 — empty state and onboarding

### Hero

- [x] Greeting "Good morning/afternoon/evening, {first name}" with sun/moon from the browser clock — `#rdb-greeting-tod`, `chat_dashboard.js` `fixGreeting` (React: `greeting.ts`)
- [x] Orb, brand mark or brand monogram — `#chat-hero` (React: a branded instance shows `logo_mark_svg` through `LogoOrMonogram` `src`, from `nav.brand.logo_mark` (an uploaded `<img>` mark resolved to its image by `rail_model._logo_image_uri`), and the monogram only when no mark is set; ported, U12, TEAG-1187)
- [x] Agent avatar in the hero (follows the cursor) — `#chat-hero-avatar`, `_paintHeroAvatar` (`AgentAvatar` `track`)
- [x] Agent name as the page heading and picker — `#chat-agent-select` (slice 2's `AgentPicker`, moved into the hero as its `h1`)
- [x] Agent description, fallback "{brand} answers from your company's own data…" — `#chat-agent-desc`, `_paintTopicDescription` (topic copy on an empty topic too)
- [x] Reach line: "Everything you can reach", "Nothing connected yet", "Nothing shared with you yet", "Narrowed to specific tables.", connection issues; links Choose data, Check access, See its data, Check the source — `#chat-agent-reach`, `_paintReach`, `_paintConnectionIssues` (React: `reachLine.ts` from `GET /api/chat/landing`; names are `ResourceChip`s)
- [x] "Skills" line — `#chat-agent-skills`, `_paintSkills`
- [x] Shared-agent trust line ("Answers with your access…", "Paused because {owner} left…") — `#chat-trust`, `_paintTrustLine` (React: `trustLine.ts` over `GET /api/v1/agents/{id}/reach`)
- [x] First-visit lede "Ask in plain language…" — `#chat-lede`
- [x] Admin setup state: "Set up {brand} for your team", lede, primary connect button — `admin_notice`
- [x] No-reach state lede "Nothing has been connected for you yet…" — `home_no_reach`
- [x] Embedded view with `?agent=` hides the hero — `#chat-capabilities`, `embedded_view`

### Suggestions

- [x] "Starter questions" list, "Loading suggestions…" — `#rdb-actions`, `updateDashboardSuggestions` (AIKit `SuggestedPrompt`; loading is a skeleton, D19)
- [x] Suggestion with blanks fills the composer; complete one sends — `_runAction`, `resolvePlaceholders` (React: the first blank is selected in the composer; the card marks a blank with a "Fill in" badge, since `SuggestedPrompt` takes a text label)
- [x] Unavailable suggestion "Not available on this instance" — `_renderActionCard` (decided: no source marks a starter unavailable any more — the server gates starters and every client-side task is `available: true` — so React has no disabled row; starters are disabled only while the composer is locked)
- [x] Admin zero-instance suggestions ("How do I connect our data?" …) — `zeroInstanceActions` (and the member pair)
- [x] Agent starters — `updateDashboardSuggestions` (unscoped agents inherit the reader's own block; provenance "from X" unless the reach line names the one source)
- [x] Failure with "Try again"; "No suggested questions for this data." — `showSuggestionFailure`, `_renderSuggestionNote` (React: a failed landing load; a failed send from a starter reports through the send notice like any send)
- [x] Suggestion errors "That suggestion is missing its question…", "The composer isn't ready yet…", "The chat isn't ready yet…" — `_runAction` (decided: React cannot reach these — blank starters are dropped and the composer and send path render with the page)
- [x] Offer "Use this same knowledge in Claude Code, Cursor or your terminal" — `#chat-empty-extras`
- [x] Footer under the empty state — `_footer.html` (decided: the SPA shell draws the footer, D53)
- [x] Hero and suggestions hide once a conversation starts and return on New chat — `hideCapabilities`, `showCapabilities`, `_markConversationStarted`

### New chat and history list

- [x] Rail "New chat" and the N shortcut start a fresh conversation — `#new-chat`, `startNewChatFromGesture`, `newChat` (React: the rail link and N open a new chat in place, `railBridge.ts`)
- [x] Leaving an empty conversation releases it — `_releaseEmptyCurrentSession` (React: `useReleaseEmpty`, archived when the reader moves on, never for main or topic threads)
- [x] `?agent=` opens a conversation with that agent — `_takeAgentSlugFromUrl`, `openAgentConversation` (React: the SPA route applies the same server redirect, `chat_conversation`; embedded panes open the agent in place, slice 1)
- [x] History list grouped Pinned, Today, Yesterday, Earlier this week, Earlier this month, Older — `loadSidebar`, `_groupSessionsByDate` (decided: the rail's own list, `rail_history.js`, draws it around the React page exactly as on every other page until the React rail (D53); React marks the open row active and reloads the list when conversations change)
- [x] Row: agent mark, title, "Slack" / "Automated" badges, status shapes (spinner / triangle / octagon / dot) and the `Paused` word (#5341, replacing the "paused" badge), active highlight — `_makeSidebarItem`, `chat_session_status.js`, `components/agent_mark.js`, `markActiveSidebar` (decided: the rail's own list, `rail_history.js`, draws it around the React page exactly as on every other page until the React rail (D53); React marks the open row active and reloads the list when conversations change)
- [x] Background runs kept out of the list — `_showsInRail`, `_isBackgroundRun` (decided: the rail's own list, `rail_history.js`, draws it around the React page exactly as on every other page until the React rail (D53); React marks the open row active and reloads the list when conversations change)
- [x] Row "⋮" menu: Pin / Unpin, Rename, Archive, Delete, Restore — `components/chat_row_menu.js` (decided: the rail's own list, `rail_history.js`, draws it around the React page exactly as on every other page until the React rail (D53); React marks the open row active and reloads the list when conversations change)
- [x] Rename dialog "Rename conversation"; archive confirm "Archive conversation?"; toast "Conversation archived" — `renameSessionPrompt`, `archiveSession` (the rail's dialogs; React toasts "Conversation archived" on the rail's change event and leaves an archived open chat)
- [x] Errors "Could not pin/unpin: …", "Could not rename: …", "Could not archive: …" — `setSessionPinned`, `renameSessionPrompt`, `archiveSession` (`rail_history.js` now toasts them through `appToast` on every page instead of staying silent off the Jinja /chat)

### Onboarding

- [x] One-time greeting "Hi, I'm {brand}…", note when no machine is connected — `chat_onboarding.js` `greetOnce` (React: a local reply after the first message while the journey's `onboarded` is false; decided: no machine note — chat.js never passes `synced`, so the Jinja note cannot show)
- [x] Coach-mark tour on the first visit (not for an admin mid-setup), taken down by the first send; "Replay the tour" — `maybeAutoLaunchTour`, `dismissTourIfShowing`, `replayTour` (React: `useWelcomeTour` launches the shared `tour.js` on a newcomer's first visit and the first send takes it down; Replay is the rail checklist's button)
- [x] "Set up {brand}" checklist: five steps, progress, collapse, close, "Hide getting started", "Restart getting started", "Complete ✓", "Getting started hidden…", "Getting started restarted" (#5341 wording) — `renderJourneyPanel`, `restartJourney`, `dismissJourney` (decided: the rail mounts the same `chat_onboarding.js` checklist on the React page, as on every non-Jinja-chat page)
- [x] Gap resolver: recommends packages for a question, "Adding…", "Done — added N packages…", failure copy, then answers the question — `maybeShowGapResolver` (React: `GapResolverCard`; after the packages are added the held question's own bubble is sent, `send` with `reuse`, so it shows once, as the Jinja page did; audit row U15)
- [x] Long-run notify offer: Telegram code ("Verify", "Verifying…", wrong code), browser notifications, "Not now" — `showNotifyNudge`, `scheduleNudge` (React: `useNotifyNudge` + `NotifyOfferCard`)

### Team topics

- [x] Topic conversation: banner "This topic is done" with Reopen; placeholder "This topic is done" — `#chat-topic-banner`, `_paintTopicBanner`, `_syncTopicChrome`
- [x] Rename topic dialog, Mark done — `renameOpenTopic`, `closeOpenTopic`, `_ensureThreadMoreMenu` (slice 1, in the ⋯ menu; decided: Open as a separate chat removed, its chat became a read-only earlier conversation after the first answer)
- [x] Topic errors — `_topicErrorMessage` (React: `topicError.ts`; decided: the open-topic limit is stated without the number, as Jinja does when the server sends none)
- [x] Opening a topic marks it read — `_markTopicRead` (React: marks the topic read on open and refreshes the rail)

### Channels (`can_chat_channels`)

- [x] Channel view: agent eyebrow, title, Settings — `#channel-view`, `chat_channels.js` (React: `channel/ChannelView`, `/chat?channel=` and `?channel_thread=`; the agent name links to the agent panel page)
- [x] Members popover: filter people, list ("Only you so far", "You (…)"), "Add people" — `#cc-members`, `#cc-members-pop`
- [x] Status banner (archived, paused, restricted, removed) — `#cc-status`
- [x] Team topics list, "New team topic" + Start, "Done team topics" toggle, "No done team topics." — `#cc-new-thread`, `#cc-thread-list`, `#cc-closed-toggle`
- [x] Topic head: title, Rename (Save / Cancel), "Mark done" / "Reopen" — `#cc-thread-head`, `#cc-rename` (Mark done confirms through `ConfirmAction`)
- [x] Messages with "Load earlier messages (N unread above)", "New since …" divider, Agent / Person labels — `#cc-messages`, `#cc-earlier`
- [x] Working line with Stop — `#cc-working`, `#cc-stop`
- [x] Composer with slash menu, Send, help line — `#cc-composer`, `#cc-menu`, `#cc-ask-help` (decided: the channel menu is the `@` mention menu, so it is `PromptInput` `mentions`)
- [x] Channel error copy (not a member, archived, agent unavailable, too many open topics, message too long, "Write a message first." …) — `chat_channels.js`

## Flip gate — new look (Evgeniia, #5344) and #5341

Ticked only once React /chat renders it through her patterns on AIKit (agreed on #5344, comment 6360908679).

- [x] Answer action row: Copy, Save as artifact, Make it an agent, thumbs (decided, TEAG-3236: no row under an answer where bubbles take reactions; Copy, Pin to Home and Run details sit in the bubble's ⋯ menu (`ReactableBubble` `extra`), the agent offers an artifact or an agent as a next step, and only a thread without bubble reactions keeps `AnswerFooter` with Copy and the thumbs)
- [x] "How I got this": SQL, filters, documents (decided: folded into the answer's single process line, the AIKit step group above the text, whose step details show the raw query and results; the "Filtered by" line and the trail's own links to search hits, tables and terms are dropped, documents and tables stay reachable from the Sources row; steps parsed from the answer's tool calls by `trailSteps.ts`, the port of `chat_answer_trail.js`; still derives the source chips)
- [x] Source chips built from what Agnes queried (React: `trailSteps.derivedClaims` merged into the declared claims before AIKit `AnswerSources`)
- [x] Files as cards (React: every composer upload is an AIKit `AttachmentChip` card — `status` for uploading/failed, the file size in `trailing`)
- [x] @ mentions (React: AIKit `PromptInput` `mentions`; tables from `/api/catalog/tables`, artifacts from `/api/artifacts`, people for admins from `/api/users`; the pick inserts the `@Label [kind:id]` token the Jinja head writes, `mentions.ts`)
- [x] Ask anywhere (⇧⌘O) with its context chip (React: her `AskPalette` island is already mounted by the rail on `/chat`; the sent question's "About" chip is parsed by `askContextBlock.ts` and drawn as a `ResourceChip` link)
- [x] Failed answers that read calmly and survive a reload (React: a `turn_failed` history marker becomes a notice in `chatErrorCopy` words with Retry, and live error notices offer Retry too; `chatErrorRetryable` is the Jinja rule)
- [x] Her `Composer` theming our `PromptInput`, and `AskPalette` (React: `AskPalette` is in; `PromptInput` wears her `Composer` box through `shellClassName={composerShellClass}` from `patterns/Composer`, inside her `AiBeam`, which beams only while an answer runs; two rows via `composerShellStackedClass`; @keboola/design 15.1)
- [x] #5341 status language (React: every chat use of `StatusMark`, `Note` and `StateView` was re-checked against #5341 and already uses its words and shapes: loading and failure states over `StateView`; the new trail marks a failed step with `StatusMark` tone `failed`)

## Flip gate — new-look layout (Evgeniia)

- [x] Answer footer as one quiet row under a hairline: Sources · How I got this · Assumptions N "N on own judgment", each opening below the row (React: `ChatAnswerFoot`, `ChatFootToggle`, `ChatFootPanel` from `patterns/ChatThread`; AIKit `AnswerSources` stays the sources row)
- [x] Suggested actions as outlined buttons under the action row (React: `ChatAnswerWithAfter` + `ChatSuggestions`)
- [x] Compact thread header: title, agent chip, quiet icon actions, the ⋯ menu (Copy transcript lives there), then the agent panel toggle last on the right (React: `ChatThreadHeader`, `ChatAgentChip`)
- [x] User message without avatar or a copy row; its time is the bubble's tooltip (React: AIKit `MessageBubble` defaults)
- [x] New chat: the composer under the headline, starter questions as centred chips under it; while setup is pending only the setup heading, lede and action show (React: `ChatLanding` `composer` slot, `ChatStarterChips`)
- [x] One-line composer: + and the attach icon left, send right (React: AIKit `PromptInput` `variant="inline"`, tools in `prefix`)
- [x] Approval card leads with "{brand} needs your OK" and the hand icon (React: `ChatCardEyebrow` as `ToolCallApproval` `eyebrow`)
- [x] A chat opened in an agent's pane runs as that agent, shows its name and opens with its greeting, without per-message avatars (React: the shell's `framed` bootstrap flag, read only by the chat route so links in the pane still open in the main window; the pane's `agent` is the new session's `agent_slug`, the greeting comes from the picker row)

## Decided changes from the Jinja chat (Evgeniia, 23 Oct)

- [x] Reading column 720px, shared by the thread, its notices and the composer (`chatColumn`)
- [x] No avatar on each answer; the header carries who answers
- [x] The time above a stretch of messages, never per answer: `ChatTimeMark` before a message that comes an hour or more after the one before (`timeMarks`); answer actions, where a thread still has them, stay muted and show on hover or keyboard focus (`ChatAnswerFrame`, `ChatAnswerActions`)
- [x] Suggested actions are quiet full-width rows under the latest answer only (`ChatSuggestions`)
- [x] How I got this and Assumptions open as light panels with a hairline instead of filled cards
- [x] The composer is the Composer pill: the new-look AIKit input override in `look-next.css` skips `.composer-shell > form`, so the beam follows its corners

- [x] No step list in the answer: while the agent works, one status line in its own words names the running step (`liveStatus`); a finished answer lists no steps (superseded the one `InlineStepGroup` process line, TEAG-2864)
- [x] Assumptions: the footer row counts sources and the ones not checked; assumptions open from it, and only the ones made on Agnes's own judgment carry a mark
- [x] A failed turn reads as one line in the reading column with Retry and Details (`ChatInlineNotice`), and the failed answer above it drops its action row
- [x] Pending approvals and questions dock above the composer (all of them, capped and announced politely, `ChatDock`); once decided they stay in the thread as a record

## Decided changes from the chat audit (Evgeniia, 30 Oct)

- [x] Before the first words the thinking orb and a quiet activity line show instead of the plain spinner (`ChatThinking`)
- [x] A finished answer shows a step line only when its run ended on a failed step or a step came back with a definition warning (`ProgressLine`; superseded the `InlineStepGroup statusMark` line, TEAG-2864)
- [x] Sources and assumptions are one quiet line, "N sources · N not checked · N assumptions"; the list shows on hover, focus, click or tap, grouped into used, named, named but not checked, and assumptions; a source opens its detail in the side panel, which stays for details only (`ChatFootHover`, `ChatSourceList`; AIKit `AnswerSources` stays for the classic look)
- [x] Files an answer made are cards that open the preview, with download and save on hover (`ChatFileCards`)

## Boot hand-offs

- [x] Home ask hand-off: question and files read once, 60 s old at most; a new chat with an empty box sends it (after the files are attached), otherwise it prefills above the draft — `_takeHomeAsk`, `_takeHomeFiles` (React: `takeHomeAsk`, `takeHomeFiles` in `patterns/askHandoff.ts`, applied by `useBootHandoffs.ts`)
- [x] Toast when fewer files arrive than Home counted: "The files from Home did not arrive…" / "Some files from Home could not be attached…" (warn, 6 s) — `_takeHomeFiles` boot use (React: `homeFilesShortfall` in `useBootHandoffs.ts`; `addFiles` now returns how many it attached)
- [x] `about` record: a sent question that starts with the Home text carries `about` on `user_msg` once, never on a run reply — `_homeAbout`, `pendingAbout` in `submitUserMessage` (React: `ComposerContext.about`, `aboutFor`, `SendContext.about`; `UserMsgFrame.about` is in the frame schema and its generated types)
- [x] "About:" chip on the echoed bubble and after a reload: issue key, title, meeting start time, a link only for `https://` — `_dayContextChip`, `splitDayContext` (React: `dayContext.ts` `dayChip` read by `userBlocks.ts` and by `UserMessage` for the echo, drawn as the `ResourceChip` in `SentAttachments`; decided: a timed meeting shows date and time through `formatTimestamp`, not the clock alone)
- [x] Home tool hand-off: `agnes.home.tool` read once for a new chat without `?q=`, draft prefilled when the box is empty, then the + menu dialog opens — `_takeHomeTool` (React: `takeHomeTool`, `useBootHandoffs.ts`, `ChatPage` owns the dialog the `Composer` shows)
- [x] `?q=` seeded question: prefilled above any draft, never sent, then `q` is removed from the address — boot `_seededQ`, `_withLinkedQuestion` (React: `useBootHandoffs.ts`, `linkedQuestion.ts`, `onClearQuestion` in `routes/chat.tsx`)
- [x] `?agent=<slug>` outside the embedded pane with agent conversations on: `GET /api/v1/agent-conversations` with the agent picker list: the ref is resolved to an agent id (a slug only among the caller's own agents, as the server resolves it) and the list row with that id gives the session; open that session in this chat (replace); the embedded pane looks up its main conversation the same way (`findMainConversation`), so an agent without one sends no request that answers 404; 409 `agent_conversations_disabled` falls back to a new chat with that agent; an agent the list does not show gets its conversation created with the `POST` of the same path (decided: the Jinja agent landing is not ported, its start is `openMainConversation(ref, {create:true})`, so the click opens the conversation directly) — `_takeAgentSlugFromUrl`, `openMainConversation` (React: `useAgentLink.ts` `findMainConversation` and `openMainConversation`, `chatApi.rail`, `agents` and `ensureMainConversation`)
- [x] `?agent=<slug>` with agent conversations off: an unknown agent is picked for the first session, a named non-default agent opens its page, `agent` is removed from the address — `_takeAgentSlugFromUrl` (React: `useAgentLink.ts` `agentLinkOutcome`)

## Pin to Home and Discuss in Agnes (TEAG-944)

- [x] Pin to Home on an answer whose query returned one number: the last such query of the turn, titled from the column alias or the question; shown for a finished answer only — `_notePinCandidate`, `_turnPinCandidates`, `pinCandidate`, `singleNumber`, `tileTitle` (React: `pinHome.ts` `pinCandidates`, `lastPinCandidate`, read from the message's tool parts through `trailSteps.parsedResult`; errored calls skipped)
- [x] Pin to Home entry, "Pinned to Home" label after a pin, toast with an "Open Home" link, "Already on Home" on a 200, failure copy per `pin_limit`, `not_a_single_number`, `view_as_read_only` — `_buildPinToHomeButton`, `pinToHome`, `PIN_COPY`, `pinFailureCopy` (React: `AnswerFooter` `extraActions`, `pinHome.ts` `PIN_COPY` and `pinFailureCopy`, `homeDashboardApi.pinFromQuery` reading the 200 or 201 status)
- [x] Pin to Home gate: Home dashboard on, artifacts on, Postgres, and not viewing as someone else — `_pinToHomeAvailable` (React: bootstrap `chat_pin_to_home`, set by `app/web/spa.py` from `_chat_pin_to_home_enabled()` and `is_view_as`; decided: the view-as check is folded into the server flag, since the Jinja head read the same state from `data-view-as`)
- [x] `?data_app=<slug>` starts a `data-app-discuss` conversation with `profile_context.data_app_slug`, never with memory off, and removes the link from the address; a failed start toasts the cap or chat error copy, else "you may not have access to build it" — `_takeDataAppSlugFromUrl`, `_dataAppStartMessage`, `_memoryOffForNewChat` (React: `discussLink.ts` `data_app` intent, `useDiscussStart.ts`, `chatApi.createDataAppDiscuss`, `errorCopy.ts` `dataAppStartMessage`; `SessionSubject.kind` widened to `data_app` in `app/api/chat_models.py`)
- [x] "Discussing: <title>" line for a data app: title "Untitled app", link for `https?://` or a same-origin `/path`, no version, no dock, no starter chips — `_syncSubjectLine` `kind === "data_app"` (React: `useDiscussSubject.ts` `dataAppSubject`, `ChatPage` `DiscussSubject`, `artifactTarget.ts` `dataAppTitle` and `subjectHref`)

## Interactive views (React only, no Jinja counterpart)

- [x] An answer's ` ```agnes-view ` fence is drawn as a validated, interactive view; a fence still streaming shows a skeleton; an invalid fence shows a quiet note with the raw data behind a toggle; parts that fail validation are left out with a count (`genui/schema.ts` `parseView`, `genui/ChatViewBlock.tsx`, `AnswerMarkdown`)
- [x] View state (ticks, picks, open day, tab, filter) is kept per chat and view content in `localStorage`; the next message carries a `[Your view of “…”: …]` line the bubble shows as a "With your view of" chip (`genui/viewState.ts`, `genui/viewContext.ts`, `userBlocks.ts`, `SentAttachments`)
- [x] Copy answer turns a view into plain text (`genui/plain.ts`, `plainCopy.ts`); Slack and Teams get it as markdown cards (`app/chat/answer_views.py`, `reply_cards.visible_reply`)

## Not ported (decided)

- [ ] "Allow for session" approval button (decided: removed in #4196; history still labels old `allow_session` decisions). Back as "… and don't ask again in this chat" (TEAG-1523), offered only when the request frame allows it (`allow_session !== false`, never on a plan)
- [ ] Approval expiry countdown (decided: deferred)
- [ ] Separate Stop button (decided: replaced by the design system's single send/stop button)
- [ ] IME Enter guard (decided: dropped)
- [ ] Up/Down jumping to follow-up suggestions (decided: Up/Down is prompt history only)
