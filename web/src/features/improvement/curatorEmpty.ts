import { domainLabel } from './format'
import type { ReviewRoles } from './paths'
import type { Domain } from './types'
import { pluralWord } from '../../patterns/pluralize'
import { currentBrand } from '../../brand'

const joinNames = (names: readonly string[]): string =>
  names.length < 2
    ? names.join('')
    : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`

export const curatorEmptyText = (roles: ReviewRoles, domains: readonly Domain[]): string | null => {
  if (roles.isAdmin || roles.curatedDomainIds.length === 0) return null
  const names = roles.curatedDomainIds.map((id) => domainLabel(domains, id))
  const which = pluralWord(names.length, 'the domain you own', 'the domains you own')
  return `Nothing waiting in ${joinNames(names)}, ${which}. Proposals appear after ${currentBrand().full} analyses conversations.`
}
