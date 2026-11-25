export interface ShardInfo {
  index?: number
  label?: string | null
  outcome?: string | null
  files_done?: number | null
  files_seen?: number | null
  expected?: number | null
  checkpoint_at?: string | null
  stuck?: boolean
  error?: string | null
}

export interface RunInfo {
  id?: string | null
  outcome?: string | null
  phase?: string | null
  stored_status?: string | null
  mode: string
  files_done?: number | null
  files_seen?: number | null
  filtered_by_age?: number | null
  error?: string | null
  checkpoint_at?: string | null
  shards?: ShardInfo[] | null
  shards_done?: number | null
  shards_total?: number | null
  planning_progress?: { folders_done?: number; folders_total?: number } | null
  scan_ocr?: { disabled_reason?: string | null } | null
}

export interface FactsInfo {
  phase_active?: boolean
  docs_done?: number | null
  docs_total?: number | null
  orphans_swept?: number | null
  coverage_docs_flagged?: number | null
  coverage_rows_untied?: number | null
  facts_passes_total?: number | null
  facts_passes_running?: number | null
  facts_docs_per_hour?: number | null
  facts_eta_seconds?: number | null
}

export interface FleetRow {
  connection_id: string
  connection_name?: string | null
  run: RunInfo | null
  stuck?: boolean
  files_per_min?: number | null
  facts?: FactsInfo | null
  token_totals?: { input_tokens?: number; output_tokens?: number } | null
  estimated_cost_usd?: number | null
  cost_status?: string | null
  cost_models?: string[] | null
  cost_shared?: boolean
  cost_shared_with?: string[] | null
  checkpoint_age_s?: number | null
  next_run_at?: string | null
  failed_items_count?: number
  empty_items_count?: number
}

export interface ProviderCondition {
  reason?: string
  provider?: string
  model?: string
  region?: string
  message?: string
  retry_after_s?: number | null
}

export interface FleetTotals {
  active?: number
  files_per_min?: number | null
  facts_docs_done?: number
  stuck?: number
  estimated_cost_usd?: number | null
  cost_note?: string
}

export interface FleetBody {
  connections: FleetRow[]
  totals: FleetTotals
  conditions: ProviderCondition[]
  jobs: Record<string, { queued?: number; running?: number }>
  llmUsageCostUsd: number | null
}

export interface CountBytes {
  count: number
  bytes: number
}

export interface ExtensionRow {
  extension: string
  indexed: CountBytes
  rejected: CountBytes
  processing: CountBytes
  pending: CountBytes
  needs_review: CountBytes
  failed: number
  empty_text: number
}

export interface ReasonRow {
  reason: string
  count: number
  by_extension: Record<string, number>
}

export interface BreakdownBody {
  reconciliation: { seen: number; indexed: number; accounted_for: number; unexplained: number }
  runs: { considered: number; with_report: number; progress_only: number }
  failures: {
    empty_text?: { count: number } | null
    truncated?: boolean
    listed?: number
    by_reason: ReasonRow[]
  }
  by_extension: ExtensionRow[]
}

export interface CompletenessRow {
  label: string
  kind?: string
  expected: number | null
  indexed: number
  rejected: number
  failed: number
  empty: number
  skipped_unsupported: number
  oversize: number
  gap: number | null
  status: string
}

export interface UncoveredFolder {
  drive_id: string
  parent_id: string
  parent_path: string
  item_id: string
  name: string
  path: string
  scoped_siblings: number
  nested_scopes: number
}

export interface CompletenessBody {
  rows: CompletenessRow[]
  total: CompletenessRow
  uncovered_folders?: UncoveredFolder[]
  provisional?: boolean
  cached?: boolean
  as_of?: string | null
  caveats?: string[]
}

export type Scope = 'active' | 'all'
