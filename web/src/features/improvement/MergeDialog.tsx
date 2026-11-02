import { Button, FormGroup, Label, Select } from '@keboola/design'
import { useState } from 'react'
import { DialogShell } from '../../patterns/DialogShell'
import { StateView } from '../../patterns'
import type { StatementDraft } from './edit-statement'
import { mergeBody, mergedDraft } from './merge'
import { ProposalFields } from './ProposalFields'
import type { MergeBody, ProposalSummary } from './types'

export interface MergeDialogProps {
  proposal: ProposalSummary
  targets: ProposalSummary[] | undefined
  busy: boolean
  onCancel: () => void
  onMerge: (keepId: string, body: MergeBody) => void
}

export function MergeDialog({ proposal, targets, busy, onCancel, onMerge }: MergeDialogProps) {
  const [keepId, setKeepId] = useState<string | null>(null)
  const [draft, setDraft] = useState<StatementDraft | null>(null)
  const keep = targets?.find((t) => t.id === keepId) ?? targets?.[0]
  const shown = draft ?? (keep ? mergedDraft(keep, proposal) : null)
  const choose = (id: string) => {
    const next = targets?.find((t) => t.id === id)
    setKeepId(id)
    setDraft(next ? mergedDraft(next, proposal) : null)
  }

  return (
    <DialogShell
      open
      size="large"
      title="Merge into another proposal"
      body="The proposal you choose keeps the statement below and the evidence of both. This one closes as merged, and the checks run again on the new statement."
      initialFocusId="imp-statement"
      onDismiss={onCancel}
      actions={
        <>
          <Button variant="invisible" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          {keep && shown && (
            <Button
              onClick={() => onMerge(keep.id, mergeBody(keep, proposal, shown))}
              disabled={busy}
              disabledReason={
                shown.statement.trim() === '' ? 'Enter the merged statement.' : undefined
              }
            >
              {busy ? 'Merging…' : 'Merge and re-check'}
            </Button>
          )}
        </>
      }
    >
      {targets === undefined ? (
        <StateView state="loading" message="Loading proposals" />
      ) : !keep || !shown ? (
        <StateView
          state="empty"
          message="No other waiting proposal names the same domains and scope."
        />
      ) : (
        <>
          <FormGroup>
            <Label htmlFor="imp-merge-into">Merge into</Label>
            <Select
              id="imp-merge-into"
              items={targets.map((t) => ({ value: t.id, label: t.title || t.statement }))}
              value={keep.id}
              onValueChange={(value) => choose(String(value))}
            />
          </FormGroup>
          <ProposalFields
            title={shown.title}
            statement={shown.statement}
            disabled={busy}
            onTitleChange={(title) => setDraft({ ...shown, title })}
            onStatementChange={(statement) => setDraft({ ...shown, statement })}
          />
        </>
      )}
    </DialogShell>
  )
}
