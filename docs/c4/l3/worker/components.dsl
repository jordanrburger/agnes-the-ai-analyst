group "Job runtime" {
    wkRuntime = component "Job runtime" "Durable jobs: lane slots claim with claim_next (FOR UPDATE SKIP LOCKED, a fresh lease_token per claim), heartbeat at a third of the lease, reap expired leases and drain on shutdown; a stale slot's late write is rejected by its lease_token. Lanes are heavy, light, agent and extraction, chosen with AGNES_WORKER_LANES; a process that runs extraction also starts an implicit interactive lane for sharepoint-folder-reindex. register_all_kinds holds the handlers for about 50 job kinds; agent_response and agent_run register only where a live ChatManager exists." "Python" {
        properties {
            "code" "app/worker/__init__.py app/worker/runtime.py app/worker/registry.py app/worker/wakeup.py app/worker/kinds.py"
        }
    }
    wkProductJobs = component "Agent, support, voice and wallet jobs" "Handlers for agent_run (a durable agent run on the agent lane, registered only on a process with a live ChatManager) and agent-job-sweep (registered on every worker); support-sync retries of the support mirror; voice-call-post and voice-call-sweep summaries; wallet-reconcile and wallet-catalog-sync." "Python" {
        properties {
            "code" "app/worker/kinds_agent_run.py app/worker/kinds_support_sync.py app/worker/kinds_voice.py app/worker/kinds_wallet_*.py"
        }
    }
    wkDeliveries = component "Outbound deliveries" "One SSRF-hardened, HMAC-signed webhook transport (resolve and pin before every send) for agent and artifact webhooks, plus the agent-job-deliveries outbox with exponential backoff, artifact watch digests and relays to Slack, Telegram and webhook channels, mention delivery and expiry reminders. A user-supplied URL leaves the instance only through this transport." "Python, HTTPS" {
        properties {
            "code" "app/chat/webhook_delivery.py app/artifacts/watch_delivery.py app/worker/kinds_artifact_expiry.py app/worker/kinds_artifact_mentions.py app/worker/kinds_agent_job_deliveries.py"
        }
    }
}

group "Data path" {
    wkKeboola = component "Keboola connector" "Pulls registered Keboola Storage tables into extracts/keboola: DuckDB extension ATTACH first, Storage API exports with signed-URL slice downloads as the fallback, skipping tables unchanged upstream and merging incremental and partitioned tables. Every output is published atomically; the Storage API clients refuse an endpoint that differs from an operator-configured Keboola endpoint pin, and with no pin any stack URL is accepted." "Python, DuckDB Keboola extension" {
        properties {
            "code" "connectors/keboola/**"
        }
    }
    wkBigQuery = component "BigQuery connector" "The single entry point for BigQuery: config and credentials (key file, ADC through the metadata server, per-user delegated OAuth), DuckDB BigQuery sessions, dry-run cost estimates, job labels and metadata. The extractor writes remote views for remote rows and materializes registered SQL to data/*.parquet under the per-materialize byte budget; the api role loads the same package for remote queries, so a change here changes query-time behaviour too." "Python, DuckDB BigQuery extension" {
        properties {
            "code" "connectors/bigquery/**"
        }
    }
    wkDatabricks = component "Databricks connector" "A Statement Execution API client with no SDK: materializes registered SQL to parquet, runs per-query remote execution under byte_limit, binds policy parameters, probes connectivity and can ATTACH Unity Catalog (experimental). A capped remote result is refused, never returned short; the client enforces an operator-configured Databricks endpoint pin and discovery checks the ATTACH host allowlist, and with neither configured any host is accepted." "Python, Statement Execution API" {
        properties {
            "code" "connectors/databricks/**"
        }
    }
    wkSnowflake = component "Snowflake connector" "Connects through DuckDB's snowflake community extension to ATTACH accounts for remote rows, materialize registered SQL to parquet, browse the catalog and read remote columns. A host outside the ATTACH host allowlist is refused before the secret is created; with no allowlist configured any host passes." "Python, DuckDB Snowflake extension" {
        properties {
            "code" "connectors/snowflake/**"
        }
    }
    wkOrchestrator = component "SyncOrchestrator" "Scans /data/extracts, validates every source and table identifier, ATTACHes each extract.duckdb and either rebuilds server.duckdb and swaps it atomically (legacy) or copy-ingests into DuckLake, always under rebuild_mutex() (an in-process lock plus a Postgres advisory lease). Also holds the sync_state key resolver and the sync_schedule evaluator." "Python, DuckDB" {
        properties {
            "code" "src/orchestrator.py src/scheduler.py src/sync_state_key.py"
        }
    }
    wkExtractContract = component "Extract contract and remote-attach gate" "Helpers every writer of the extract.duckdb contract uses: atomic parquet publish (temp file plus os.replace, so no reader sees a partial file), per-type validation of source_connections config, table-to-connection resolution, the gate deciding which sources may replay _remote_attach, and cleanup of orphaned _remote_attach rows." "Python, DuckDB" {
        properties {
            "code" "src/parquet_publish.py src/connection_resolver.py src/connection_specs.py src/remote_attach_gate.py src/remote_attach_cleanup.py"
        }
    }
    wkProfiler = component "Data profiler" "Per-table and per-column statistics, alerts and sample rows over the extracts tree, profiled one table per fresh subprocess during data-refresh so a large table cannot exhaust the process; the generic JSON-over-stdin subprocess runner it shares with JSON Schema evaluation; and the prompt and parse core of agnes admin autodoc-tables." "Python, DuckDB" {
        properties {
            "code" "src/profiler.py src/_profiler_worker.py src/table_autodoc.py src/_subprocess_runner.py"
        }
    }
    wkMirror = component "Object store and distribution mirror" "The vendor-neutral ObjectStore protocol with one S3-compatible implementation, and the _mirrored.json marker index the manifest trusts before it issues a signed URL. Resolves to none, meaning app-served downloads, when signed URLs are off or no bucket is configured; it never fails a manifest build." "Python, S3" {
        properties {
            "code" "src/object_store.py src/distribution.py"
        }
    }
}

group "Document path" {
    wkCrawler = component "SharePoint crawler" "The SharePoint document pipeline: per-drive Graph delta crawl with persisted delta links, shard planning, conversion and anonymization of each file in a memory-capped child process, ingest into corpus tables, change-notification subscriptions and completeness checks. Also mirrors item permissions into source-scoped groups and collection grants. A document that cannot be anonymized is never ingested raw, and under-sharing is surfaced, never granted silently." "Python, Microsoft Graph" {
        properties {
            "code" "connectors/sharepoint/**"
        }
    }
    wkConvert = component "Document conversion" "The one document-to-markdown converter behind every ingest path: Docling or markitdown for Office, LibreOffice resave for legacy formats, pypdfium2 with heading and table reconstruction for PDF, LLM OCR for scans without a text layer, vision transcription for images. It reports a deterministic error class rather than emitting wrong structure." "Python" {
        properties {
            "code" "src/ingest/convert.py src/ingest/pdf_structure.py src/ingest/scan_ocr.py src/ingest/vision.py src/ingest/text_extract.py src/ingest/confluence.py"
        }
    }
    wkAnonymize = component "Anonymization" "Deterministic regex tier plus an optional LLM entity-recognition tier that replace entities with per-instance HMAC pseudonyms and unified aliases. The key is an operator-set environment variable when present (named by extraction.anonymization.hmac_key_env and checked against an allowlist), otherwise the vault row anonymization/hmac_key, provisioned once with an audit row; with a self-hosted detector configured, documents never fall back to a cloud model." "Python" {
        properties {
            "code" "src/anonymization*.py"
        }
    }
    wkFacts = component "Fact extraction" "The LLM stage after a crawl: each document is read once with one system prompt plus the instance ontology, over synchronous calls or Anthropic Message Batches. Results go through the same facts ingest core as the HTTP route, so audience validation and the orphan sweep cannot differ." "Python, LLM" {
        properties {
            "code" "connectors/sharepoint/facts_extraction.py connectors/sharepoint/facts_prompt.py"
        }
    }
    wkLlmClient = component "LLM extraction client" "A provider-agnostic structured-extraction client built from the instance ai block: Anthropic json_schema, Claude on Vertex, or any OpenAI-compatible endpoint with a json_schema to json_object to prompt-JSON fallback, plus deadlines and tracing. The api, worker and gateway all use it, so an interface change ripples across every role." "Python" {
        properties {
            "code" "connectors/llm/**"
        }
    }
}

group "Content and analytics" {
    wkMemoryCapture = component "Corporate memory capture" "Corporate memory capture and review: the signal pass over analysed conversations stores memory_signals; proposal review applies improvement proposals to memory_items within the user's curated domains, automatically under the auto approval policy; corporate-memory-import copies legacy knowledge_items into memory_items; and the legacy corporate-memory job (a no-op when corporate_memory_v2 is on) sends every user's CLAUDE.local.md plus the catalog to one LLM call that must preserve item ids." "Python, LLM" {
        properties {
            "code" "src/corporate_memory/** src/memory_detection_logging.py services/corporate_memory/** app/worker/kinds_corporate_memory.py"
        }
    }
    wkSessionAnalysis = component "Session facet analysis" "Conversation facet extraction (deterministic facets, one structured LLM call with the transcript fenced as untrusted, reconciliation where recorded fact overrides the model) and the Postgres-only jobs around it: session-facets, session-topics fit and assign, conversation-export, client-session projection and next-action mining. The export advances its watermark only after a 2xx." "Python, LLM" {
        properties {
            "code" "src/session_analysis/** app/worker/kinds_session_facets.py app/worker/kinds_session_topics.py app/worker/kinds_conversation_export.py app/worker/kinds_client_session_projection.py app/worker/kinds_next_action_mining.py"
        }
    }
    wkSessionCollector = component "Session collector" "Legacy session-collector job that copies home-directory transcripts into /data/user_sessions; a no-op wherever AGNES_SKIP_LEGACY_COLLECTOR=1, which every compose service sets." "Python" {
        properties {
            "code" "services/session_collector/**"
        }
    }
    wkKnowledgePackaging = component "Knowledge packaging and digests" "Builds one DuckDB file per Collection (chunks and embeddings) for the manifest and local search, and regenerates admin-defined digests only when their source fingerprints change." "Python" {
        properties {
            "code" "src/knowledge_packaging.py src/knowledge_digests.py"
        }
    }
    wkMarketplaceSync = component "Marketplace sync" "Clones or fast-forwards each registered marketplace into DATA_DIR/marketplaces/<slug>, seeds the bundled and contributed marketplaces, parses marketplace-metadata.json and mirrors its external assets. Repository tokens travel only in the git subprocess environment, never argv." "Python, git" {
        properties {
            "code" "src/marketplace.py src/marketplace_asset_*.py src/marketplace_metadata*.py src/marketplace_urls.py src/marketplace_listing.py src/skill_contribution.py"
        }
    }
    wkArtifactsJobs = component "Artifacts maintenance jobs" "Artifacts background work: draining the two-phase blob-deletion outbox, expiring reserved uploads and reconciling the bucket under one instance-wide lease; LLM summaries and the code review that viewer-mode live data waits on; usage telemetry export. GC never decides a key is safe to delete, and a head version without a passing review never hands reader rows to author JavaScript." "Python" {
        properties {
            "code" "src/artifacts/gc.py src/artifacts/summaries.py src/artifacts/code_review*.py src/artifacts/usage_telemetry.py"
        }
    }
}
