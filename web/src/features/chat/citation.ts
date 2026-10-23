import type { components } from '../../api/schema'
import { isCitationKind, safeHref, type CitationKind } from './sources'

export type Citation = components['schemas']['Citation']
export type CitationTerm = components['schemas']['CitationTerm']

export interface ClaimRef {
  kind: CitationKind
  ref: string
  verified: boolean | null
}

export type CitationOutcome =
  | { kind: 'denied'; detail: string }
  | { kind: 'found'; citation: Citation }

export interface Citations {
  onOpen: (claim: ClaimRef, anchor: string) => void
}

export const claimRefOf = (claim: {
  kind: string
  ref: string
  verified?: boolean | null
}): ClaimRef | null => {
  const ref = claim.ref.trim()
  return isCitationKind(claim.kind) && ref
    ? { kind: claim.kind, ref, verified: claim.verified ?? null }
    : null
}

export const termClaim = (term: CitationTerm): ClaimRef | null =>
  term.kind && term.ref ? { kind: term.kind, ref: term.ref, verified: null } : null

export const sameClaim = (a: ClaimRef, b: ClaimRef) => a.kind === b.kind && a.ref === b.ref

export const withReturn = (href: string | null | undefined, chatId: string | null): string => {
  const safe = safeHref(href)
  if (!safe || !chatId) return safe
  return `${safe}${safe.includes('?') ? '&' : '?'}from_chat=${encodeURIComponent(chatId)}`
}

export const missingTitle = (kind: string): string => {
  if (kind === 'metric') return 'No metric with this id'
  if (kind === 'glossary') return 'Not in the glossary'
  if (kind === 'table') return 'No table with this id'
  return 'No file matches this citation'
}

export const ambiguousTitle = (kind: string): string =>
  kind === 'document' ? 'More than one file matches this citation' : 'More than one match'

export const refsLabel = (citation: Citation): string => {
  if (citation.status === 'missing') return 'Terms that mention it'
  if (citation.kind === 'metric') return 'Reads from'
  return 'See also'
}

export const verdictCopy = (verified: boolean | null): string | null => {
  if (verified === true) return 'A tool call in this answer used this.'
  if (verified === false) {
    return 'No tool call in this answer touched this — it was named, nothing ran on it.'
  }
  return null
}
