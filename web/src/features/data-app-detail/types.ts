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

export function queryCostEnabledOf(app: object): boolean {
  return (app as { query_cost_enabled?: boolean | null }).query_cost_enabled === true
}

export function usageTrackingOf(app: object): boolean {
  return (app as { usage_tracking?: boolean | null }).usage_tracking === true
}

export interface DataAppReadiness {
  state: string
  ready: boolean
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
