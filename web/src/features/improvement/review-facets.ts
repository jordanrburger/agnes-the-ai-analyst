import type { Facet } from '../../patterns'
import { autopilotOn } from './autopilot'
import { STATUS_FACET, type StateFacet } from './proposal-columns'
import { checkState } from './check-state'
import { domainLabel, label, TARGET_LABELS } from './format'
import type { Kind } from './proposalList'
import {
  actionLabel,
  actionOptions,
  checkOptions,
  domainOptions,
  NO_DOMAIN_LABEL,
  type FacetCounts,
} from './reviewFilters'
import type { Domain, ProposalSummary } from './types'

const kindOf = (row: ProposalSummary): Kind =>
  row.target_kind === 'semantic_model' ? 'semantic_model' : 'memory'

const withCounts = (counts: Record<string, number> | undefined) => (counts ? { counts } : {})

const checkFacet = (checks: readonly string[], counts: FacetCounts): Facet<ProposalSummary> => ({
  key: 'check',
  label: 'Check',
  values: (row) => [checkState(row).label],
  order: checks,
  ...withCounts(counts.check),
})

const stateFacets = (
  state: StateFacet,
  checks: readonly string[],
  counts: FacetCounts,
): Facet<ProposalSummary>[] => {
  if (state === 'none') return []
  return autopilotOn() ? [STATUS_FACET] : [STATUS_FACET, checkFacet(checks, counts)]
}

export function reviewFacets(
  domains: readonly Domain[],
  kinds: readonly Kind[],
  status: string,
  counts: FacetCounts = {},
  state: StateFacet,
): Facet<ProposalSummary>[] {
  const actions = actionOptions(kinds)
  const checks = checkOptions(kinds, status)
  const domainNames = domainOptions(domains)
  const targets = kinds.map((kind) => label(TARGET_LABELS, kind))
  const facets: Facet<ProposalSummary>[] = [
    {
      key: 'action',
      label: 'Action',
      values: (row) => [actionLabel(kindOf(row), row.action)],
      order: actions,
      ...withCounts(counts.action),
    },
    ...stateFacets(state, checks, counts),
    ...(autopilotOn()
      ? []
      : [
          {
            key: 'domain',
            label: 'Domain',
            multi: true,
            values: (row: ProposalSummary) =>
              row.domain_ids.length > 0
                ? row.domain_ids.map((id) => domainLabel(domains, id))
                : [NO_DOMAIN_LABEL],
            order: domainNames,
            ...withCounts(counts.domain),
          },
        ]),
  ]
  if (kinds.length > 1)
    facets.unshift({
      key: 'target',
      label: 'Target',
      values: (row) => [label(TARGET_LABELS, row.target_kind)],
      order: targets,
      ...withCounts(counts.target),
    })
  return facets
}
