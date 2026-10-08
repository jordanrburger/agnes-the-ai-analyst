group "Session lifecycle" {
    gwChatApi = component "Chat API" "The /api/chat REST and WebSocket routes (sessions, streaming and join, uploads, session files, citations, co-presence) and the Slack HTTP events endpoint. Routes that drive a live session (create, prepare, stream, join, kill, co-presence leave) answer 503 chat_disabled without a local ChatManager; history reads, uploads, citations, session files and the Slack endpoints work from the repository alone." "FastAPI, WebSocket" {
        properties {
            "code" "app/api/chat.py app/api/chat_*.py app/api/slack.py"
        }
    }
    gwAgentSessions = component "Agent sessions API" "The agent API: POST /api/v1/agents/{slug}/responses (with the durable-runs switch on every call becomes an agent_run job through the agent_job_protocol outbox and a synchronous call waits for it; otherwise it runs on the local ChatManager or is queued as an agent_response job), multi-turn sessions streamed as AG-UI SSE, run reads and attention, and depth-1 delegation that spawns the delegate under the original caller's identity. A coordination lease serializes turns per session." "FastAPI, SSE" {
        properties {
            "code" "app/api/agent_runtime.py app/api/agent_sessions.py app/api/agent_sse.py app/api/agent_delegation.py"
        }
    }
    gwChatManager = component "ChatManager" "Owns every live chat and agent session on its replica: create, spawn through a sandbox provider, turn pump, seq-stamped broadcast, idle reap, takeover of a foreign session, delegation and auto-title. Built only in a gateway-role process; a session's live state exists only on the replica holding its chat:{id} lease." "Python" {
        properties {
            "code" "app/chat/__init__.py app/chat/manager.py app/chat/persistence.py app/chat/types.py app/chat/config.py app/chat/audit.py app/chat/auto_title.py app/chat/session_status.py app/chat/session_export.py app/chat/message_parts.py app/chat/readiness.py app/chat/harness.py app/chat/grant_seed.py app/chat/conversation_link.py app/chat/agent_display.py app/chat/thumbnail_gate.py app/chat/session_identity.py app/chat/copresence_summary.py"
        }
    }
    gwRouting = component "Routing lease" "chat:{id} names the one gateway replica holding a session's live sandbox. Claimed on spawn and renewed on the idle-reaper heartbeat; an unreachable backend counts as a lost claim." "Python" {
        properties {
            "code" "app/chat/routing.py"
        }
    }
    gwReplay = component "Replay and inbound streams" "Every outbound frame gets a monotonic seq in a bounded chat-out:{id} stream, so a reconnect with ?last_seq receives the missed frames, or a full_refresh signal once they have aged out of the 1000-frame stream. A command that lands on a non-owning replica is forwarded through chat-in:{id}." "Python" {
        properties {
            "code" "app/chat/replay.py app/chat/inbound.py app/chat/frame_seq.py"
        }
    }
    gwNotifications = component "Notifications WebSocket" "/api/notifications/ws: each socket subscribes to the notify:{user} channel. The route closes on a process without the gateway role." "FastAPI, WebSocket" {
        properties {
            "code" "app/api/notifications_ws.py"
        }
    }
}

group "Sandbox and workspace" {
    gwProvider = component "Sandbox providers" "The SandboxProvider protocol with two engines: docker, which makes every container call through apps-runner and never touches the Docker socket, and kai-agent, the default chat provider, whose SSE stream is translated into runner frames. Staging the transcript, CLI wheel and uploads is provider-agnostic." "Python" {
        properties {
            "code" "app/chat/provider.py app/chat/docker_provider.py app/chat/kai_engine_provider.py app/chat/kai_engine_files.py app/chat/sandbox_runner_client.py app/chat/sandbox_staging.py app/chat/sandbox_uploads.py"
        }
    }
    gwWorkspace = component "Workspace and profile staging" "Seeds each user's workspace from the initial workspace template and builds per-session directories with the RBAC-filtered CLAUDE.md, marketplace plugins, corporate-memory rules, the user's memory notes, the skills catalog and agent profiles. Everything is resolved for the session's content identity, never a wider one." "Python" {
        properties {
            "code" "app/chat/workdir.py app/chat/workspace_prompt.py app/chat/marketplace_payload.py app/chat/memory_rules.py app/chat/user_memory_rules.py app/chat/skills_catalog.py app/chat/profiles.py app/chat/profile_context.py app/chat/agent_profile.py"
        }
    }
    gwFileIntake = component "File intake and previews" "Upload type allowlists for chat and collections, connector attachment catalogues, OOXML structural previews, per-slide deck images rendered with LibreOffice and cached by content hash, and image thumbnails." "Python" {
        properties {
            "code" "src/corpus_allowlist.py src/attachment_sources.py src/chat_upload_types.py src/office_preview.py src/deck_preview.py src/images/__init__.py src/images/thumbnail.py"
        }
    }
}

group "Agent runs and answers" {
    gwAgentRuns = component "Agent runs" "Runs agents called as an API: one-shot and durable agent jobs with the agent_job_protocol outbox, a start deadline and one terminal seam for cancel and close; headless and SSE sinks over ChatManager; json_schema structured output (prompt steering plus post-validation); unattended tool approvals; owner execution profiles bounded by operator ceilings. Untrusted JSON Schemas are evaluated only in a resource-limited child process." "Python" {
        properties {
            "code" "app/chat/agent_jobs.py app/chat/agent_job_turns.py app/chat/agent_outcome.py app/chat/agent_run_*.py app/chat/agent_start_deadline.py app/chat/agent_usage.py app/chat/headless.py app/chat/streaming_sink.py app/chat/structured_output.py app/chat/tool_approvals.py app/agent_execution_policy.py app/agent_run_access.py src/schema_evaluation.py src/_schema_eval_worker.py"
        }
    }
    gwGrounding = component "Answer grounding and suggestions" "Checks what an answer claims against the tool calls in the chat: resolves document claims to RBAC-safe links, derives artifact sources, and serves suggested starters, memory follow-ups and the data overview. A declared source no tool call touched is still shown, marked unverified; the verdict is advisory and recomputed on read, never stored." "Python" {
        properties {
            "code" "app/chat/sources.py app/chat/artifact_sources.py app/chat/document_links.py app/chat/suggestions.py app/chat/next_actions_memory.py app/chat/data_overview.py app/chat/data_overview_source.py"
        }
    }
    gwArtifactChat = component "Ask Agnes in artifacts" "The artifact-companion profile (read-only, bound to one artifact version) and the artifact-discuss profile (unbound, or bound to an artifact and following its head): grounds a reader's text, element and region selections against the stored version, stages selection images and renders approval previews for artifact writes. A reader can discuss only what they can open." "Python" {
        properties {
            "code" "app/chat/artifact_companion.py app/chat/artifact_chat.py app/chat/artifact_attachments.py app/chat/artifact_selection*.py app/chat/approval_preview.py"
        }
    }
    gwArtifacts = component "Artifact harvest" "At turn end copies the files the agent wrote under /work/outputs in its sandbox to the object store and registers them in agent_artifacts, scoped to the session and turn. Best-effort: a no-op without an object store." "Python" {
        properties {
            "code" "app/chat/artifact_harvest.py"
        }
    }
    gwTurnHandoff = component "Turn handoff and model credentials" "Seams the secret broker and auto-title rely on: keyless upstream credentials (Anthropic workload-identity token exchange, Google access tokens for Vertex), the per-turn record ChatManager publishes so a broker on any replica can attribute a call to the turn, and the usage and timing counters the broker writes and ChatManager drains once per turn. No credential from here may reach the sandbox." "Python" {
        properties {
            "code" "app/auth/wif.py app/auth/vertex_gcp.py app/chat/turn_usage.py app/chat/turn_context.py"
        }
    }
}

group "Surfaces" {
    gwSlackBot = component "Slack bot" "The Slack surface, running inside the gateway process: signature-verified HTTP events, slash commands and interactivity, or one Socket Mode connection held under the slack-socket-mode lease. Binds Slack users to Agnes users with a six-digit code and streams turns into threaded replies. services/teams_bot holds a Bot Framework verifier no runtime code imports." "Python, Slack Bolt" {
        properties {
            "code" "services/slack_bot/** services/teams_bot/**"
        }
    }
    gwVoice = component "Voice call endpoints" "The browser voice WebSocket (/api/v1/agents/{slug}/voice, ticket-authenticated) and Twilio phone-call webhooks and media stream. Twilio signatures are validated on every webhook and stream; sockets close on a process without the gateway role." "FastAPI, WebSocket" {
        properties {
            "code" "app/api/voice_*.py"
        }
    }
}
