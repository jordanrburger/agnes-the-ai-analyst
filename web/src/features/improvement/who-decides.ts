import { domainLabel, nextStep, type NextStep } from './format'
import type { Domain, ProposalSummary } from './types'

export type WhoDecides = NonNullable<ProposalSummary['who_decides']>

const joinNames = (names: readonly string[]): string =>
  names.length < 2
    ? names.join('')
    : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`

const namedDomains = (whoDecides: WhoDecides, domains: readonly Domain[]): string =>
  joinNames(whoDecides.domain_ids.map((id) => domainLabel(domains, id)))

const everyNamedDomain = (whoDecides: WhoDecides, domains: readonly Domain[]): string => {
  const names = namedDomains(whoDecides, domains)
  const count = whoDecides.domain_ids.length
  if (count === 1) return names
  return count === 2 ? `both ${names}` : `all of ${names}`
}

const article = (word: string): string => (/^[aeiou]/i.test(word) ? 'an' : 'a')

export const needsDeciderText = (whoDecides: WhoDecides, domains: readonly Domain[]): string => {
  if (whoDecides.kind === 'admins') return 'Needs an admin'
  if (whoDecides.kind === 'no_shared_curator')
    return `Needs an admin: no one curates ${everyNamedDomain(whoDecides, domains)}`
  if (whoDecides.domain_ids.length > 1)
    return `Needs a curator of ${everyNamedDomain(whoDecides, domains)}`
  const name = namedDomains(whoDecides, domains)
  return `Needs ${article(name)} ${name} curator`
}

export const decidedByText = (whoDecides: WhoDecides, domains: readonly Domain[]): string => {
  if (whoDecides.kind === 'admins') return 'An admin'
  if (whoDecides.kind === 'no_shared_curator')
    return `An admin: no one curates ${everyNamedDomain(whoDecides, domains)}`
  if (whoDecides.domain_ids.length > 1)
    return `A curator of ${everyNamedDomain(whoDecides, domains)}, or an admin`
  return `${namedDomains(whoDecides, domains)} curators or an admin`
}

export const viewerNextStep = (
  proposal: Parameters<typeof nextStep>[0] & Pick<ProposalSummary, 'can_decide' | 'who_decides'>,
  domains: readonly Domain[],
  canOpenAccess: boolean,
): NextStep | null => {
  const step = nextStep(proposal, domains, canOpenAccess)
  if (!step || proposal.can_decide || !proposal.who_decides) return step
  return { label: needsDeciderText(proposal.who_decides, domains) }
}
