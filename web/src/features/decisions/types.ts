import type { components } from '../../api/schema'

export type Decision = components['schemas']['CompanyDecisionOut']
export type DecisionList = components['schemas']['CompanyDecisionListOut']
export type DecisionInput = components['schemas']['CompanyDecisionIn']
export type DecisionStatusFilter =
  'active' | 'pending' | 'superseded' | 'retired' | 'rejected' | 'all'

export interface DecisionSearch {
  status?: Exclude<DecisionStatusFilter, 'active'>
  q?: string
}

export const DECISIONS_PATH = '/decisions'

export function decisionPath(id: string): string {
  return `${DECISIONS_PATH}/${encodeURIComponent(id)}`
}

export function newDecisionPath(supersedes?: string): string {
  const path = `${DECISIONS_PATH}/new`
  return supersedes ? `${path}?supersedes=${encodeURIComponent(supersedes)}` : path
}
