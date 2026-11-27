import { domainLabel } from './format'
import type { Domain, ProposalSummary } from './types'

type CosignFields = Pick<ProposalSummary, 'cosigns' | 'domain_ids'>

export const cosignText = (proposal: CosignFields, domains: readonly Domain[]): string | null => {
  const cosigns = proposal.cosigns ?? []
  if (cosigns.length === 0) return null
  const signed = new Map(cosigns.map((cosign) => [cosign.domain_id, cosign]))
  return proposal.domain_ids
    .map((id) => {
      const cosign = signed.get(id)
      const domain = domainLabel(domains, id)
      return cosign
        ? `${domain}: approved by ${cosign.name ?? 'a domain owner'}`
        : `${domain}: waiting`
    })
    .join(' · ')
}

export const cosignableDomain = (
  proposal: Pick<ProposalSummary, 'cosigns' | 'domain_ids' | 'can_decide' | 'who_decides'>,
  curatedDomainIds: readonly string[],
): string | null => {
  if (proposal.can_decide || proposal.who_decides?.kind !== 'no_shared_curator') return null
  const signed = new Set((proposal.cosigns ?? []).map((cosign) => cosign.domain_id))
  return proposal.domain_ids.find((id) => curatedDomainIds.includes(id) && !signed.has(id)) ?? null
}
