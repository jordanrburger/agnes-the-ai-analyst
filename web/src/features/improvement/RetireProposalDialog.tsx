import { useState } from 'react'
import { ConfirmAction } from '../../patterns'
import { NoteField } from './NoteField'
import { describeReach } from './reach'
import type { DecisionBody, Domain, ProposalSummary } from './types'

export interface RetireProposalDialogProps {
  open: boolean
  proposal: ProposalSummary
  domains: Domain[]
  busy: boolean
  onCancel: () => void
  onApprove: (body: DecisionBody) => void
}

export function RetireProposalDialog({
  open,
  proposal,
  domains,
  busy,
  onCancel,
  onApprove,
}: RetireProposalDialogProps) {
  const [note, setNote] = useState('')
  const reach = describeReach(proposal.shared_with, domains).text
  return (
    <ConfirmAction
      open={open}
      title={`Retire “${proposal.title}”?`}
      body={`It stops reaching ${reach}. Its history, evidence and checks stay.`}
      confirmLabel="Retire"
      busyLabel="Retiring…"
      busy={busy}
      tone="danger"
      onCancel={onCancel}
      onConfirm={() => onApprove({ decision: 'approve', note: note.trim() || null })}
    >
      <NoteField
        id="imp-retire-proposal-note"
        label="Note (optional)"
        value={note}
        onChange={setNote}
      />
    </ConfirmAction>
  )
}
