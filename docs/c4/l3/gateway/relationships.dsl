gwChatApi -> gwChatManager "Starts sessions, sends turns, streams frames" "in-process"
gwChatApi -> gwSlackBot "Hands signature-verified Slack events, commands and interactivity over" "in-process"
gwChatApi -> coordination "Join tickets; replay and inbound streams" "Redis"
gwChatApi -> appState "chat_sessions and chat_messages" "SQL"
gwChatApi -> objectStore "Promotes session deliverables to stored files" "S3"
gwChatApi -> apiArtifacts "Saves a session file as an artifact" "in-process"

gwAgentSessions -> gwChatManager "run_one_shot, create_session, handle_delegation" "in-process"
gwAgentSessions -> wkProductJobs "Queues an asynchronous response as an agent_response job" "job queue"
gwAgentSessions -> coordination "Per-session turn lease" "Redis"
gwAgentSessions -> appState "agent_runs, jobs and session artifacts" "SQL"
gwAgentSessions -> apiBroker "Checks the monthly token budget before a run" "in-process"

gwChatManager -> gwRouting "Claims, renews and releases chat:{id}" "in-process"
gwChatManager -> gwReplay "Stamps a seq on every outbound frame" "in-process"
gwChatManager -> gwProvider "Spawns, pauses, resumes and kills the session's sandbox" "in-process"
gwChatManager -> gwWorkspace "Prepares the session workdir before spawn" "in-process"
gwChatManager -> gwArtifacts "Harvests the files a turn produced" "in-process"
gwChatManager -> gwGrounding "Builds the sources block from the turn's tool calls" "in-process"
gwChatManager -> gwAgentRuns "Records agent turns as agent_runs rows" "in-process"
gwChatManager -> gwTurnHandoff "Publishes the turn record; reads broker-metered usage" "in-process"
gwChatManager -> gwSlackBot "Streams a Slack-started turn back through SlackSinkBridge" "in-process"
gwChatManager -> apiBroker "Checks the token budget; mints kai-agent engine session tokens" "in-process"
gwChatManager -> appState "chat_sessions, chat_messages, participants and user_workdirs" "SQL"
gwChatManager -> coordination "Per-user session status pub/sub" "Redis"
gwChatManager -> anthropic "Auto-title, called directly and not through the broker" "HTTPS"
gwChatManager -> vertex "Auto-title when the chat provider is Vertex" "HTTPS"

gwRouting -> coordination "Acquires, renews, reads and releases the chat:{id} lease" "Redis"

gwReplay -> coordination "chat-out:{id} and chat-in:{id} streams" "Redis"

gwNotifications -> coordination "Subscribes to notify:{user}" "Redis"

gwProvider -> appsRunner "up, pause, resume, rm and stdin; NDJSON frame stream; file read and write" "HTTP + bearer"
gwProvider -> kaiAgent "Turns, stop, approval and sandbox file reads" "HTTP + SSE, engine JWT"
gwProvider -> stateDisk "Bind-mounts the user's workspace into the docker sandbox" "File"

gwWorkspace -> stateDisk "Per-user workspace and session directories" "File"
gwWorkspace -> apiWorkspaceTemplates "Renders the workspace CLAUDE.md; reads the initial workspace template" "in-process"
gwWorkspace -> apiMarketplaceServer "Packages the caller's filtered marketplace for the sandbox" "in-process"
gwWorkspace -> apiKnowledgeApi "Corporate memory as .claude/rules/km_*.md" "in-process"
gwWorkspace -> appState "Agent rows for the spawn-time profile and scope" "SQL"

gwFileIntake -> wkConvert "Converts a deck to PDF with LibreOffice" "in-process"
gwFileIntake -> apiJiraConnector "Jira attachment catalogue" "in-process"

gwAgentRuns -> appState "agent_runs, the agent_job_protocol outbox and execution profiles" "SQL"
gwAgentRuns -> wkProductJobs "Queues agent_run jobs" "job queue"
gwAgentRuns -> gwChatManager "Attaches headless and streaming sinks for one turn" "in-process"
gwAgentRuns -> coordination "Per-job pub/sub channel" "Redis"
gwAgentRuns -> apiWalletPayments "Spend mandates for agent runs" "in-process"

gwGrounding -> apiAccess "Checks RBAC before linking a document" "in-process"
gwGrounding -> apiGrants "Accessible tables for the data overview" "in-process"
gwGrounding -> appState "table_registry, usage ranking and document rows" "SQL"

gwArtifactChat -> apiArtifactsReader "Checks the reader's role on the version" "in-process"
gwArtifactChat -> apiArtifactsService "Reads the published version to ground a selection" "in-process"
gwArtifactChat -> gwProvider "Stages selection images into the sandbox uploads" "in-process"
gwArtifactChat -> apiArtifacts "Previews comment and publish payloads" "in-process"

gwArtifacts -> gwProvider "Reads output files from the sandbox" "in-process"
gwArtifacts -> objectStore "Uploads harvested files" "S3"
gwArtifacts -> appState "agent_artifacts rows" "SQL"

gwTurnHandoff -> anthropic "Workload-identity token exchange" "HTTPS"
gwTurnHandoff -> vertex "Google access tokens" "HTTPS"
gwTurnHandoff -> coordination "Turn record and per-turn usage counters" "Redis"

gwSlackBot -> gwChatManager "Runs a direct message or mention as a chat turn" "in-process"
gwSlackBot -> slack "Threaded replies, ephemeral messages and reactions" "HTTPS"
gwSlackBot -> slack "Receives events over Socket Mode" "WebSocket"
gwSlackBot -> appState "Slack binding codes and audit rows" "SQL"
gwSlackBot -> coordination "slack-socket-mode leader lease" "Redis"

gwVoice -> apiVoice "Bridges the call to a voice session" "in-process"
gwVoice -> coordination "Voice tickets and call leases" "Redis"
gwVoice -> appState "voice_calls rows" "SQL"
