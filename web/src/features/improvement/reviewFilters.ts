import type { FacetSelection } from '../../patterns'
import { CHECK_WORDS } from './check-state'
import { ACTION_LABELS, domainLabel, label, TARGET_LABELS } from './format'
import type { FacetSource, Kind } from './proposalList'
import type { Domain, ProposalAction, ProposalCheck, ProposalPage } from './types'

export const NO_DOMAIN = 'none'
export const NO_DOMAIN_LABEL = 'No domain'
export const EDIT_LABEL = 'Edit'

export type ReviewFacetKey = 'target' | 'action' | 'check' | 'domain'
export type KindFacet = Exclude<ReviewFacetKey, 'domain'>
export type FacetCounts = Partial<Record<ReviewFacetKey, Record<string, number>>>

const MEMORY_ACTIONS: readonly ProposalAction[] = ['create', 'update', 'retire', 'resolve_conflict']
const NOT_CHECKED: ProposalCheck = 'not_checked'
const DECIDED_WITHOUT: ProposalCheck = 'decided_without'
const MEMORY_CHECKS = (Object.keys(CHECK_WORDS) as ProposalCheck[]).filter(
  (check) => check !== NOT_CHECKED,
)

const DECIDED_WITHOUT_LABELS: Record<string, string> = {
  applied: 'Applied without checks',
  rejected: 'Rejected without checks',
}

export const actionLabel = (kind: Kind, action: string): string =>
  kind === 'semantic_model' ? EDIT_LABEL : label(ACTION_LABELS, action)

export const checkLabel = (check: string, status: string): string =>
  check === DECIDED_WITHOUT
    ? (DECIDED_WITHOUT_LABELS[status] ?? 'Decided without checks')
    : (CHECK_WORDS[check as keyof typeof CHECK_WORDS] ?? check)

export const domainName = (domains: readonly Domain[], id: string): string =>
  id === NO_DOMAIN ? NO_DOMAIN_LABEL : domainLabel(domains, id)

export const actionOptions = (kinds: readonly Kind[]): string[] => [
  ...(kinds.includes('memory')
    ? MEMORY_ACTIONS.map((action) => actionLabel('memory', action))
    : []),
  ...(kinds.includes('semantic_model') ? [EDIT_LABEL] : []),
]

const checksIn = (status: string): ProposalCheck[] =>
  DECIDED_WITHOUT_LABELS[status] ? [...MEMORY_CHECKS, DECIDED_WITHOUT] : MEMORY_CHECKS

const UNCHECKED_KINDS: readonly Kind[] = ['semantic_model', 'skill']

export const checkOptions = (kinds: readonly Kind[], status: string): string[] => [
  ...(kinds.includes('memory') ? checksIn(status).map((check) => checkLabel(check, status)) : []),
  ...(kinds.some((kind) => UNCHECKED_KINDS.includes(kind))
    ? [checkLabel(NOT_CHECKED, status)]
    : []),
]

export const domainOptions = (domains: readonly Domain[]): string[] => [
  ...domains.map((domain) => domain.name),
  NO_DOMAIN_LABEL,
]

const picked = (selection: FacetSelection, key: ReviewFacetKey): readonly string[] =>
  selection[key] ?? []

const actionsFor = (kind: Kind, names: readonly string[]): ProposalAction[] | null => {
  if (names.length === 0) return []
  if (kind === 'semantic_model') return names.includes(EDIT_LABEL) ? [] : null
  const actions = MEMORY_ACTIONS.filter((action) => names.includes(actionLabel('memory', action)))
  return actions.length > 0 ? actions : null
}

const checksFor = (
  kind: Kind,
  names: readonly string[],
  status: string,
): ProposalCheck[] | null => {
  if (names.length === 0) return []
  if (UNCHECKED_KINDS.includes(kind))
    return names.includes(checkLabel(NOT_CHECKED, status)) ? [] : null
  const checks = checksIn(status).filter((check) => names.includes(checkLabel(check, status)))
  return checks.length > 0 ? checks : null
}

const targetFor = (kind: Kind, names: readonly string[]): boolean =>
  names.length === 0 || names.includes(label(TARGET_LABELS, kind))

const domainIdsFor = (domains: readonly Domain[], names: readonly string[]): string[] => {
  const ids = [
    ...domains.filter((domain) => names.includes(domain.name)).map((domain) => domain.id),
    ...(names.includes(NO_DOMAIN_LABEL) ? [NO_DOMAIN] : []),
  ]
  return ids.length > 0 ? ids : [...names]
}

export interface KindRequest {
  kind: Kind
  excludedBy: KindFacet[]
  action?: ProposalAction[]
  check?: ProposalCheck[]
  domain_id?: string[]
}

export const kindRequest = (
  kind: Kind,
  selection: FacetSelection,
  domains: readonly Domain[],
  status: string,
): KindRequest => {
  const actions = actionsFor(kind, picked(selection, 'action'))
  const checks = checksFor(kind, picked(selection, 'check'), status)
  const domainNames = picked(selection, 'domain')
  const excludedBy: KindFacet[] = [
    ...(targetFor(kind, picked(selection, 'target')) ? [] : (['target'] as const)),
    ...(actions === null ? (['action'] as const) : []),
    ...(checks === null ? (['check'] as const) : []),
  ]
  return {
    kind,
    excludedBy,
    ...(actions && actions.length > 0 ? { action: actions } : {}),
    ...(checks && checks.length > 0 ? { check: checks } : {}),
    ...(domainNames.length > 0 ? { domain_id: domainIdsFor(domains, domainNames) } : {}),
  }
}

export const requestFilters = ({
  action,
  check,
  domain_id,
}: KindRequest): Pick<KindRequest, 'action' | 'check' | 'domain_id'> => ({
  ...(action ? { action } : {}),
  ...(check ? { check } : {}),
  ...(domain_id ? { domain_id } : {}),
})

const relabel = (
  counts: Readonly<Record<string, number>> | undefined,
  toLabel: (value: string) => string,
): Record<string, number> => {
  const out: Record<string, number> = {}
  for (const [value, count] of Object.entries(counts ?? {})) {
    const shown = toLabel(value)
    out[shown] = (out[shown] ?? 0) + count
  }
  return out
}

export type CountedPage = Pick<
  ProposalPage,
  'total' | 'action_counts' | 'check_counts' | 'domain_counts'
>

export const kindFacetCounts = (
  kind: Kind,
  page: CountedPage,
  domains: readonly Domain[],
  status: string,
  only?: KindFacet,
): FacetCounts => {
  const all: FacetCounts = {
    target: { [label(TARGET_LABELS, kind)]: page.total ?? 0 },
    action: relabel(page.action_counts, (action) => actionLabel(kind, action)),
    check: relabel(page.check_counts, (check) => checkLabel(check, status)),
    domain: relabel(page.domain_counts, (id) => domainName(domains, id)),
  }
  return only ? { [only]: all[only] } : all
}

export const mergeFacetCounts = (all: readonly FacetCounts[]): FacetCounts => {
  const out: FacetCounts = {}
  for (const counts of all)
    for (const [key, values] of Object.entries(counts) as [
      ReviewFacetKey,
      Record<string, number>,
    ][]) {
      const merged = (out[key] ??= {})
      for (const [value, count] of Object.entries(values))
        merged[value] = (merged[value] ?? 0) + count
    }
  return out
}

export const labelledFacetCounts = (
  sources: readonly FacetSource[] | undefined,
  domains: readonly Domain[],
  status: string,
): FacetCounts | undefined =>
  sources
    ? mergeFacetCounts(
        sources.map((source) =>
          kindFacetCounts(source.kind, source.page, domains, status, source.only),
        ),
      )
    : undefined
