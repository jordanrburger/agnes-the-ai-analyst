import type { components } from '../../api/schema'

export type DataAppDetail = components['schemas']['DataAppDetailOut']
export type DataAppPatchPayload = components['schemas']['PatchDataAppRequest']
export type DataAppPatchResult = components['schemas']['DataAppPatchOut']
export type DataAppDeployResult = components['schemas']['DataAppDeployOut']
export type DataAppStopResult = components['schemas']['DataAppStopOut']
export type DataAppLogs = components['schemas']['DataAppLogsOut']

export interface BroadShareConfirmation {
  error: 'broad_share_needs_confirmation' | 'recipient_missing_package_grant'
  hint: string
}
