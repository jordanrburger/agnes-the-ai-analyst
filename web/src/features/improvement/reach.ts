import { autopilotOn } from './autopilot'
import { domainLabel, isUnknownDomain, type SharedWith } from './format'
import type { Domain } from './types'
import { pluralWord } from '../../patterns/pluralize'

export interface Reach {
  text: string
  reason: string | null
  fixDomainId: string | null
}

function namesOf(domains: readonly Domain[], ids: readonly string[]): string {
  return ids.map((id) => domainLabel(domains, id)).join(', ')
}

function firstKnown(domains: readonly Domain[], ids: readonly string[]): string | null {
  return ids.find((id) => !isUnknownDomain(domains, id)) ?? null
}

function reachText(shared: SharedWith, domains: readonly Domain[]): string {
  const autopilot = autopilotOn()
  if (shared.kind === 'everyone') return 'Everyone'
  if (shared.kind === 'admins_only')
    return autopilot && shared.unshared_domains.length > 0 ? 'Everyone' : 'Admins only'
  const groups = shared.groups.join(', ')
  if (autopilot || shared.narrowed_by.length === 0) return groups
  return `${groups}, only those who can read ${namesOf(domains, shared.narrowed_by)}`
}

function unsharedReason(
  shared: SharedWith,
  domains: readonly Domain[],
  canOpenAccess: boolean,
): string | null {
  if (shared.unshared_domains.length === 0 || autopilotOn()) return null
  const names = namesOf(domains, shared.unshared_domains)
  const verb = pluralWord(shared.unshared_domains.length, "isn't", "aren't")
  const fact = `${names} ${verb} shared with any group`
  const shareable = shared.unshared_domains.filter((id) => !isUnknownDomain(domains, id))
  if (canOpenAccess || shareable.length === 0) return fact
  return `${fact}. Ask an admin to share ${namesOf(domains, shareable)}.`
}

export function describeReach(
  shared: SharedWith,
  domains: readonly Domain[],
  retired = false,
  canOpenAccess = true,
): Reach {
  if (retired) return { text: 'No one (retired)', reason: null, fixDomainId: null }
  return {
    text: reachText(shared, domains),
    reason: unsharedReason(shared, domains, canOpenAccess),
    fixDomainId:
      canOpenAccess && !autopilotOn() ? firstKnown(domains, shared.unshared_domains) : null,
  }
}
