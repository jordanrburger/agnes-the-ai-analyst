import type { components } from '../../api/schema'

export type DataAppDetail = components['schemas']['DataAppDetailOut']
export type DataAppCollaborator = components['schemas']['CollaboratorOut']
export type DataAppCollaborators = components['schemas']['CollaboratorsOut']
export type DataAppPatchPayload = components['schemas']['PatchDataAppRequest']
export type DataAppPatchResult = components['schemas']['DataAppPatchOut']
export type DataAppDeployResult = components['schemas']['DataAppDeployOut']
export type DataAppStopResult = components['schemas']['DataAppStopOut']
export type DataAppLogs = components['schemas']['DataAppLogsOut']
export type DataAppSecret = components['schemas']['DataAppSecretOut']
export type DataAppSecretsList = components['schemas']['DataAppSecretsListOut']
export type DataAppSecretSetResult = components['schemas']['DataAppSecretSetOut']
export type DataAppSecretUnsetResult = components['schemas']['DataAppSecretUnsetOut']
export type DataAppDeployment = components['schemas']['DataAppDeploymentOut']
export type DataAppDeploymentsList = components['schemas']['DataAppDeploymentsOut']
export type DataAppDeploymentDetail = components['schemas']['DataAppDeploymentDetailOut']
export type DataAppFile = components['schemas']['DataAppFileOut']
export type DataAppFilesList = components['schemas']['DataAppFilesOut']
export type DataAppFilePutResult = components['schemas']['DataAppFilePutOut']
export type DataAppJob = components['schemas']['DataAppJobOut']
export type DataAppJobsList = components['schemas']['DataAppJobsOut']
export type DataAppJobRun = components['schemas']['DataAppJobRunOut']
export type DataAppJobRunsList = components['schemas']['DataAppJobRunsOut']
export type DataAppJobRunDetail = components['schemas']['DataAppJobRunDetailOut']

export interface DataAppPushAddress {
  git_clone_url: string
}

export interface DataAppUsage {
  slug: string
  usage_tracking: boolean
  days: number
  summary: { opens: number; unique_viewers: number; last_opened_at: string | null }
  daily: { day: string; opens: number; unique_viewers: number }[]
  viewers: {
    user_id: string
    name: string
    email: string | null
    opens: number
    last_opened_at: string | null
  }[]
  paths?: {
    path: string
    opens: number
    unique_viewers: number
    share: number
    last_opened_at: string | null
  }[]
}

export type QueryCostPeriod =
  | 'today'
  | 'yesterday'
  | 'last_7_days'
  | 'last_30_days'
  | 'last_90_days'

export interface DataAppQueryCost {
  slug: string
  period: QueryCostPeriod
  since: string
  until: string
  data_identity: 'owner' | 'viewer' | 'service_account'
  summary: {
    queries: number
    failed: number
    bytes_scanned: number
    bytes_billed: number
    duration_ms: number
    people: number
  }
  daily: {
    day: string
    queries: number
    bytes_billed: number
    duration_ms: number
  }[]
  by_user: {
    user_id: string
    name: string
    email: string | null
    queries: number
    bytes_scanned: number
    bytes_billed: number
    duration_ms: number
    share: number
  }[]
}

export function usageTrackingOf(app: object): boolean {
  return (app as { usage_tracking?: boolean | null }).usage_tracking === true
}

export interface DataAppReadiness {
  state: string
  ready: boolean
  checked?: boolean
}

export interface DataAppTable {
  id: string
  table_name: string
  columns: { name: string; type: string }[]
  row_count: number
  size_bytes: number
}

export interface BroadShareConfirmation {
  error:
    | 'broad_share_needs_confirmation'
    | 'recipient_missing_package_grant'
    | 'service_app_share_needs_confirmation'
  hint: string
}

export type AgentAccessStatus = 'off' | 'needs_description' | 'needs_sync' | 'ready'

export interface AgentAccessProblem {
  code: string
  detail?: string | Record<string, unknown>
}

export interface AgentAccessParameter {
  name: string
  type: string
  required: boolean
  default?: string | number | null
}

export interface AgentAccessView {
  name: string
  description?: string | null
  parameters: AgentAccessParameter[]
  row_limit: number
  source: string
  tab?: string | null
}

export interface AgentAccessMetric {
  name: string
  label: string
  description?: string | null
  unit?: string | null
  view?: string | null
  thresholds?: { warning?: number | null; critical?: number | null } | null
  direction?: string | null
  tab?: string | null
}

export interface AgentAccessChart {
  name: string
  title: string
  description?: string | null
  metric?: string | null
  goal?: string | null
  tab?: string | null
}

export interface AgentAccessTab {
  id: string
  label: string
  path: string
  description?: string | null
}

export interface AgentAccessAction {
  name: string
  description?: string
  method: string
  parameters: AgentAccessParameter[]
  tab?: string | null
}

export interface AgentRef {
  id: string
  slug: string | null
  name: string
  description?: string | null
  mine?: boolean
}

export interface AgentAccess {
  enabled: boolean
  allowed_agents?: AgentRef[] | null
  append_agents?: AgentRef[]
  status: AgentAccessStatus
  problems: AgentAccessProblem[]
  synced_at: string | null
  about: string | null
  metrics: AgentAccessMetric[]
  charts: AgentAccessChart[]
  views: AgentAccessView[]
  tabs: AgentAccessTab[]
  actions?: AgentAccessAction[]
  ui_targets?: unknown[]
}

export type AgentAccessSync = Partial<AgentAccess>

export interface AppSignalKind {
  kind: string
  label: string
  description?: string
}

export interface AppSignals {
  app: string
  declared: boolean
  source?: string
  app_state?: string
  app_deployed?: boolean
  can_start?: boolean
  last_reported_at?: string | null
  last_reported_via?: string | null
  kinds: AppSignalKind[]
  following: string[]
  follows_all: boolean
  signals: {
    id: string
    kind: string
    severity: string
    title: string
    body?: string | null
    tab?: string | null
    href?: string
    since?: string
  }[]
}
