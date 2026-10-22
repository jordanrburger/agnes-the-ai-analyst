import { Note, Timestamp } from '../../patterns'
import { approvalAddsNewItem, retiredTargetAdvice, targetRetired } from './retired-target'
import type { Item, ProposalSummary } from './types'

export interface RetiredTargetNoteProps {
  proposal: Pick<ProposalSummary, 'action' | 'target_kind'>
  current: Item | null
}

export function RetiredTargetNote({ proposal, current }: RetiredTargetNoteProps) {
  if (current === null || !targetRetired(proposal, current)) return null
  return (
    <Note
      tone="warn"
      heading={
        approvalAddsNewItem(proposal, current) ? 'Its current item was retired' : 'Already retired'
      }
    >
      “{current.title}” was retired on{' '}
      <Timestamp value={current.retired_at} mode="absolute" empty="an earlier date" />.{' '}
      {retiredTargetAdvice(proposal, current)}
    </Note>
  )
}
