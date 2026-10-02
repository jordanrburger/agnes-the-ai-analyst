import type { components } from '../../api/schema'

export type VerificationRequestItem = components['schemas']['ModerationVerificationRequestItem']
export type VerificationRequestsPage =
  components['schemas']['ModerationVerificationRequestsResponse']
export type ShareRequestItem = components['schemas']['ShareRequestItem']
export type ShareRequestsPage = components['schemas']['ShareRequestsListResponse']
export type ShareRequestDecision = 'approve' | 'reject'
