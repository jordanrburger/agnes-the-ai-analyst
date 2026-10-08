import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { LintAuditResult, LintDismissResult, LintFindingsResponse } from './types'

export function storeLintApi(api: ApiClient) {
  return {
    list: (includeDismissed: boolean): Promise<LintFindingsResponse> =>
      unwrap(
        api.GET('/api/admin/store/lint-findings', {
          params: { query: { include_dismissed: includeDismissed } },
        }),
      ),
    audit: (): Promise<LintAuditResult> =>
      unwrap(api.POST('/api/admin/store/lint-audit', { body: { force: true } })),
    dismiss: (entity_id: string, rule_id: string): Promise<LintDismissResult> =>
      unwrap(api.POST('/api/admin/store/lint-dismiss', { body: { entity_id, rule_id } })),
  }
}
