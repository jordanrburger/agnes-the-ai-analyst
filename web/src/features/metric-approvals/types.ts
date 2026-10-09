import type { components } from '../../api/schema'

export type ApprovalBlock = components['schemas']['ApprovalBlock']
export type MetricApprovalRow = components['schemas']['MetricApprovalRow']
export type ApprovalPreview = components['schemas']['ApprovalPreview']
export type ApprovalFinding = components['schemas']['ApprovalFinding']

export type OwnerFacet = 'mine' | 'all'
export type StateFacet = 'all' | 'attention' | 'approved' | 'lapsed' | 'none' | 'unassigned'

export type ContractFields = {
  time_column: string
  required_predicates: string[]
  dimensions: string[]
  grains: string[]
}

export type Contract = ContractFields & {
  table: string
  aggregate: string
  timezone: string
}
