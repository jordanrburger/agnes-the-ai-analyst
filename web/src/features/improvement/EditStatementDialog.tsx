import { Button, Checkbox } from '@keboola/design'
import { useState } from 'react'
import { DialogShell } from '../../patterns/DialogShell'
import {
  draftOfStatement,
  statementEditBody,
  statementEditChanged,
  type StatementDraft,
} from './edit-statement'
import { ProposalFields } from './ProposalFields'
import type { ProposalSummary, StatementEditBody } from './types'

export interface EditStatementDialogProps {
  proposal: ProposalSummary
  busy: boolean
  canDiscardOriginal: boolean
  onCancel: () => void
  onSave: (body: StatementEditBody) => void
}

export function EditStatementDialog({
  proposal,
  busy,
  canDiscardOriginal,
  onCancel,
  onSave,
}: EditStatementDialogProps) {
  const [base] = useState(proposal)
  const [draft, setDraft] = useState<StatementDraft>(() => draftOfStatement(proposal))
  const [discardOriginal, setDiscardOriginal] = useState(false)
  const discardsOnly = discardOriginal && Boolean(base.original_statement)
  const blocked =
    draft.statement.trim() === '' || !(statementEditChanged(base, draft) || discardsOnly)

  return (
    <DialogShell
      open
      title="Edit the statement"
      body="The checks drafted for the old statement are dropped and run again on the new one."
      initialFocusId="imp-statement"
      onDismiss={onCancel}
      actions={
        <>
          <Button variant="invisible" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button
            onClick={() => onSave(statementEditBody(base, draft, discardOriginal))}
            disabled={busy}
            disabledReason={
              draft.statement.trim() === ''
                ? 'Enter the statement.'
                : blocked
                  ? 'Change the statement first.'
                  : undefined
            }
          >
            {busy ? 'Saving…' : 'Save and re-check'}
          </Button>
        </>
      }
    >
      <ProposalFields
        title={draft.title}
        statement={draft.statement}
        disabled={busy}
        onTitleChange={(title) => setDraft((current) => ({ ...current, title }))}
        onStatementChange={(statement) => setDraft((current) => ({ ...current, statement }))}
      />
      {canDiscardOriginal && (
        <Checkbox
          checked={discardOriginal}
          disabled={busy}
          onCheckedChange={(on) => setDiscardOriginal(on === true)}
        >
          Discard the original wording (default: kept for admins)
        </Checkbox>
      )}
    </DialogShell>
  )
}
