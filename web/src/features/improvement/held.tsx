import type { ReactNode } from 'react'
import type { components } from '../../api/schema'
import type { Proposal } from './types'

type HeldTerm = components['schemas']['MemoryHeldTermOut']

const termText = ({ named, terms }: HeldTerm): string => {
  if (!terms) return `“${named}”`
  if (terms.length === 0) return `“${named}” no longer matches an agreed definition`
  return `“${named}” matches the ${terms.map((term) => `${term.kind} ${term.name}`).join(', the ')}`
}

export function heldFacts(proposal: Proposal): { label: string; value: ReactNode }[] {
  const held = proposal.held_for_people
  if (!held) return []
  const facts: { label: string; value: ReactNode }[] = [
    { label: 'Held because', value: held.explanation },
  ]
  const terms = held.defined_terms ?? []
  if (terms.length > 0)
    facts.push({ label: 'Agreed definitions', value: terms.map(termText).join('; ') })
  return facts
}
