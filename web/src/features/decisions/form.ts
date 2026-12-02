import type { FormValues, SelectOption } from '../../patterns/FormPage'
import type { DecisionInput } from './types'

export const SAME_DOMAIN = '__same__'
export const NO_DOMAIN_CHOSEN = '__choose__'
export const ORGANIZATION_WIDE = ':organization'

export interface DecisionDomain {
  id: string
  name: string
}

export type DecisionFormValues = {
  title: string
  statement: string
  rationale: string
  domain_id: string
  decided_by_user_id: string
  review_by: string
}

export function pickedArea(
  values: FormValues,
  predecessorArea?: string | null,
): string | undefined {
  const chosen = String(values.domain_id ?? '')
  if (chosen === SAME_DOMAIN) return predecessorArea ?? undefined
  return [NO_DOMAIN_CHOSEN, ORGANIZATION_WIDE, ''].includes(chosen) ? undefined : chosen
}

export function forSomeoneElse(decidedBy: unknown, me: string): boolean {
  const chosen = String(decidedBy ?? '').trim()
  return chosen !== '' && chosen !== me
}

export function emptyDecisionForm(
  superseding: boolean,
  isAdmin: boolean,
  me = '',
): DecisionFormValues {
  return {
    title: '',
    statement: '',
    rationale: '',
    domain_id: superseding ? SAME_DOMAIN : isAdmin ? ORGANIZATION_WIDE : NO_DOMAIN_CHOSEN,
    decided_by_user_id: me,
    review_by: '',
  }
}

export function readDecisionForm(values: FormValues): DecisionFormValues {
  const text = (name: keyof DecisionFormValues) => String(values[name] ?? '')
  return {
    title: text('title'),
    statement: text('statement'),
    rationale: text('rationale'),
    domain_id: text('domain_id'),
    decided_by_user_id: text('decided_by_user_id'),
    review_by: text('review_by'),
  }
}

function optional(value: string): string | null {
  const trimmed = value.trim()
  return trimmed === '' ? null : trimmed
}

export function toDecisionInput(v: DecisionFormValues, superseding: boolean): DecisionInput {
  const input: DecisionInput = {
    title: v.title.trim(),
    statement: v.statement.trim(),
    rationale: optional(v.rationale),
    decided_by_user_id: optional(v.decided_by_user_id),
    review_by: optional(v.review_by),
    source_refs: [],
  }
  if (superseding && v.domain_id === SAME_DOMAIN) return input
  const sentinels = [SAME_DOMAIN, NO_DOMAIN_CHOSEN, ORGANIZATION_WIDE]
  const domainId = sentinels.includes(v.domain_id) ? null : v.domain_id
  return { ...input, domain_id: domainId }
}

export function domainRequired(superseding: boolean, isAdmin: boolean): boolean {
  return !superseding && !isAdmin
}

export interface AreaWords {
  label: string
  choose: string
}

export const areaWords = (knowledge: boolean): AreaWords =>
  knowledge
    ? { label: 'Domain', choose: 'Choose a domain' }
    : { label: 'Domain', choose: 'Choose a domain' }

export function domainOptions(
  domains: DecisionDomain[],
  superseding: boolean,
  isAdmin: boolean,
  words: AreaWords = areaWords(false),
): SelectOption[] {
  return [
    ...(superseding ? [{ value: SAME_DOMAIN, label: 'Same as the decision it replaces' }] : []),
    ...(domainRequired(superseding, isAdmin)
      ? [{ value: NO_DOMAIN_CHOSEN, label: words.choose }]
      : []),
    ...(isAdmin ? [{ value: ORGANIZATION_WIDE, label: 'Organization-wide (admins only)' }] : []),
    ...domains.map((domain) => ({ value: domain.id, label: domain.name })),
  ]
}
