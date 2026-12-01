import type { components } from '../../api/schema'

export type Decision = components['schemas']['CompanyDecisionOut']
export type DecisionList = components['schemas']['CompanyDecisionListOut']
export type DecisionPerson = components['schemas']['DecisionPerson']
export type DecisionInput = components['schemas']['CompanyDecisionIn']
export type DecisionStatusFilter =
  | 'active'
  | 'pending'
  | 'superseded'
  | 'retired'
  | 'rejected'
  | 'all'

export interface DecisionSearch {
  status?: 'pending' | 'all'
  q?: string
}

export function holdsDecisionRights(domainIds: string[] | null | undefined): boolean {
  return domainIds === null || (domainIds !== undefined && domainIds.length > 0)
}

export const DECISIONS_PATH = '/decisions'

export function decisionPath(id: string): string {
  return `${DECISIONS_PATH}/${encodeURIComponent(id)}`
}

export function newDecisionPath(supersedes?: string): string {
  const path = `${DECISIONS_PATH}/new`
  return supersedes ? `${path}?supersedes=${encodeURIComponent(supersedes)}` : path
}

export const AGREED_SUFFIX = ', by agreement'

export const deciderLabel = (
  row: Pick<Decision, 'decided_by_user_id' | 'decided_by_name'>,
  viewerId: string | null,
): string =>
  viewerId !== null &&
  row.decided_by_user_id === viewerId &&
  !row.decided_by_name.endsWith(AGREED_SUFFIX)
    ? 'You'
    : row.decided_by_name
