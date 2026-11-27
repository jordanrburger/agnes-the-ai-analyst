import type { Facet } from '../../patterns'
import { autopilotOn } from './autopilot'
import { STATUS_FACET, type StateFacet } from './proposal-columns'
import { domainLabel, label, TARGET_LABELS } from './format'
import type { Kind } from './proposalList'
import {
  actionLabel,
  actionOptions,
  domainOptions,
  NO_DOMAIN_LABEL,
  type FacetCounts,
} from './reviewFilters'
import type { Domain, ProposalSummary } from './types'

const kindOf = (row: ProposalSummary): Kind =>
  row.target_kind === 'semantic_model' ? 'semantic_model' : 'memory'

const withCounts = (counts: Record<string, number> | undefined) => (counts ? { counts } : {})

const stateFacets = (state: StateFacet): Facet<ProposalSummary>[] =>
  state === 'status' ? [STATUS_FACET] : []

export function reviewFacets(
  domains: readonly Domain[],
  kinds: readonly Kind[],
  status: string,
  counts: FacetCounts = {},
  state: StateFacet,
): Facet<ProposalSummary>[] {
  const actions = actionOptions(kinds)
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
    ...stateFacets(state),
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
