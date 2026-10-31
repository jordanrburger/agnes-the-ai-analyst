import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type TriageHealth = components['schemas']['TriageHealth']
export type TriageReportRef = components['schemas']['TriageReportRef']
export type TriageResponderLoad = components['schemas']['TriageResponderLoad']

export function issueTriageApi(api: ApiClient) {
  return {
    health: (): Promise<TriageHealth> => unwrap(api.GET('/api/admin/issue-triage/health')),
  }
}
