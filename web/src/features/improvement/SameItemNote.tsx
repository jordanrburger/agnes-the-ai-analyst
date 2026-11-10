import { AppLink, Note } from '../../patterns'
import { ACTION_LABELS, label } from './format'
import { proposalPath } from './paths'
import type { ItemDetail, ProposalSummary } from './types'

export interface SameItemNoteProps {
  proposal: Pick<ProposalSummary, 'id' | 'needs_person'>
  current: ItemDetail | null
}

export function SameItemNote({ proposal, current }: SameItemNoteProps) {
  if (!proposal.needs_person || current === null) return null
  const others = current.open_proposals.filter((other) => other.id !== proposal.id)
  if (others.length === 0) return null
  return (
    <Note tone="neutral" heading="Other open proposals on this item">
      Decide them together:{' '}
      {others.map((other, index) => (
        <span key={other.id}>
          {index > 0 ? ', ' : ''}
          <AppLink href={proposalPath(other.id)}>
            {label(ACTION_LABELS, other.action)}: {other.title}
          </AppLink>
        </span>
      ))}
      .
    </Note>
  )
}
