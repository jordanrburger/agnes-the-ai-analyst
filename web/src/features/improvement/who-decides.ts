import { cosignText } from './cosign'
import { nextStep, type NextStep } from './format'
import type { Domain, ProposalSummary } from './types'

export type WhoDecides = NonNullable<ProposalSummary['who_decides']>

const joinNames = (names: readonly string[]): string =>
  names.length < 2
    ? names.join('')
    : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`

const knownNames = (whoDecides: WhoDecides, domains: readonly Domain[]): string[] | null => {
  const names = whoDecides.domain_ids.map((id) => domains.find((d) => d.id === id)?.name)
  return names.every((name): name is string => name !== undefined) ? names : null
}

const everyDomain = (names: readonly string[] | null): string => {
  if (!names) return 'every domain it names'
  if (names.length === 1) return joinNames(names)
  return `${names.length === 2 ? 'both' : 'all of'} ${joinNames(names)}`
}

const article = (word: string): string => (/^[aeiou]/i.test(word) ? 'an' : 'a')

export const needsDeciderText = (whoDecides: WhoDecides, domains: readonly Domain[]): string => {
  if (whoDecides.kind === 'admins') return 'Needs an admin'
  const names = knownNames(whoDecides, domains)
  if (whoDecides.kind === 'no_shared_curator')
    return `Needs an admin: ${everyDomain(names)} has no domain owner`
  if (whoDecides.domain_ids.length > 1) return `Needs a domain owner of ${everyDomain(names)}`
  const name = names ? joinNames(names) : null
  return name ? `Needs ${article(name)} ${name} domain owner` : 'Needs an owner of its domain'
}

export const decidedByText = (whoDecides: WhoDecides, domains: readonly Domain[]): string => {
  if (whoDecides.kind === 'admins') return 'An admin'
  const names = knownNames(whoDecides, domains)
  if (whoDecides.kind === 'no_shared_curator')
    return `An admin: ${everyDomain(names)} has no domain owner`
  if (whoDecides.domain_ids.length > 1)
    return `A domain owner of ${everyDomain(names)}, or an admin`
  return names ? `${joinNames(names)} domain owners or an admin` : 'Its domain owners or an admin'
}

export const withCosigns = (
  step: NextStep | null,
  proposal: Pick<ProposalSummary, 'cosigns' | 'domain_ids'>,
  domains: readonly Domain[],
): NextStep | null => {
  const cosigned = cosignText(proposal, domains)
  if (!step || !cosigned) return step
  return { ...step, detail: step.detail ? `${step.detail} ${cosigned}.` : `${cosigned}.` }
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
