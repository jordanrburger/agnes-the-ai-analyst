import type { components } from '../../api/schema'

export type StoreSubmissionDetailResponse = components['schemas']['StoreSubmissionDetailResponse']
export type StoreSubmissionAdminItem = components['schemas']['StoreSubmissionAdminItem']
export type StoreSubmissionSiblingItem = components['schemas']['StoreSubmissionSiblingItem']
export type StoreSubmissionAuditRow = components['schemas']['StoreSubmissionAuditRow']
export type StoreSubmissionOverrideResponse =
  components['schemas']['StoreSubmissionOverrideResponse']
export type StoreSubmissionActionStatusResponse =
  components['schemas']['StoreSubmissionActionStatusResponse']
export type SubmissionDeleteScope = StoreSubmissionDetailResponse['submission_delete_scope']
