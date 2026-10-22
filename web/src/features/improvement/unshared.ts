import type { SharedWith } from './format'
import type { Domain } from './types'

export interface UnsharedDomains {
  domains: Domain[]
  adminsOnlyCount: number
}

export const joinNames = (names: readonly string[]): string =>
  names.length <= 1
    ? (names[0] ?? '')
    : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`

export const unsharedDomains = (
  rows: readonly { shared_with: SharedWith }[],
  catalog: readonly Domain[],
): UnsharedDomains => {
  const named = (row: { shared_with: SharedWith }) =>
    catalog.filter((domain) => row.shared_with.unshared_domains.includes(domain.id))
  const affected = rows.filter((row) => named(row).length > 0)
  const ids = new Set(affected.flatMap(named).map((domain) => domain.id))
  return {
    domains: catalog.filter((domain) => ids.has(domain.id)),
    adminsOnlyCount: affected.filter((row) => row.shared_with.kind === 'admins_only').length,
  }
}
