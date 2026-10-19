import { domainName, type SharedWith } from './format'
import type { Domain } from './types'

export interface Reach {
  text: string
  reason: string | null
  fixDomainId: string | null
}

export function isUnknownDomain(domains: readonly Domain[], id: string): boolean {
  return domains.length > 0 && !domains.some((domain) => domain.id === id)
}

function namesOf(domains: readonly Domain[], ids: readonly string[]): string {
  return ids
    .map((id) => (isUnknownDomain(domains, id) ? 'Unknown domain' : domainName(domains, id)))
    .join(', ')
}

function firstKnown(domains: readonly Domain[], ids: readonly string[]): string | null {
  return ids.find((id) => !isUnknownDomain(domains, id)) ?? null
}

function reachText(shared: SharedWith, domains: readonly Domain[]): string {
  if (shared.kind === 'everyone') return 'Everyone'
  if (shared.kind === 'admins_only') return 'Admins only'
  const groups = shared.groups.join(', ')
  if (shared.narrowed_by.length === 0) return groups
  return `${groups}, only those who can read ${namesOf(domains, shared.narrowed_by)}`
}

function unsharedReason(shared: SharedWith, domains: readonly Domain[]): string | null {
  if (shared.unshared_domains.length === 0) return null
  const verb = shared.unshared_domains.length === 1 ? "isn't" : "aren't"
  return `${namesOf(domains, shared.unshared_domains)} ${verb} shared with any group`
}

export function describeReach(
  shared: SharedWith,
  domains: readonly Domain[],
  retired = false,
): Reach {
  if (retired) return { text: 'No one (retired)', reason: null, fixDomainId: null }
  return {
    text: reachText(shared, domains),
    reason: unsharedReason(shared, domains),
    fixDomainId: firstKnown(domains, shared.unshared_domains),
  }
}
