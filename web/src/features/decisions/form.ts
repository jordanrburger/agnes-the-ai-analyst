import type { FormValues, SelectOption } from '../../patterns/FormPage'
import type { DecisionInput } from './types'

export const SAME_DOMAIN = ''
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

export function emptyDecisionForm(superseding: boolean): DecisionFormValues {
  return {
    title: '',
    statement: '',
    rationale: '',
    domain_id: superseding ? SAME_DOMAIN : ORGANIZATION_WIDE,
    decided_by_user_id: '',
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
  const domainId =
    v.domain_id === SAME_DOMAIN || v.domain_id === ORGANIZATION_WIDE ? null : v.domain_id
  return { ...input, domain_id: domainId }
}

export function domainOptions(domains: DecisionDomain[], superseding: boolean): SelectOption[] {
  return [
    ...(superseding ? [{ value: SAME_DOMAIN, label: 'Same as the decision it replaces' }] : []),
    { value: ORGANIZATION_WIDE, label: 'Organization-wide (admins only)' },
    ...domains.map((domain) => ({ value: domain.id, label: domain.name })),
  ]
}
