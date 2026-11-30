import { FormGroup, Label, Textarea } from '@keboola/design'
import { useEffect, useState } from 'react'
import { ConfirmAction } from '../../patterns'

const PROPOSAL_BODY =
  'The people who decide for this domain see it first and approve or reject it. It is not approved automatically while it waits.'

export interface PassToOwnersDialogProps {
  open: boolean
  busy: boolean
  error?: string
  body?: string
  onCancel: () => void
  onConfirm: (reason: string) => void
}

export function PassToOwnersDialog({
  open,
  busy,
  error,
  body = PROPOSAL_BODY,
  onCancel,
  onConfirm,
}: PassToOwnersDialogProps) {
  const [reason, setReason] = useState('')
  useEffect(() => {
    if (open) setReason('')
  }, [open])
  const ready = reason.trim().length > 0
  return (
    <ConfirmAction
      open={open}
      title="Ask the Decision Owners to decide this?"
      body={body}
      confirmLabel="Send to the Decision Owners"
      busyLabel="Sending…"
      busy={busy}
      confirmDisabled={!ready}
      confirmDisabledReason="Say why the Decision Owners should decide it first"
      tone="primary"
      initialFocusId="imp-pass-reason"
      error={error}
      onCancel={onCancel}
      onConfirm={() => {
        if (ready) onConfirm(reason.trim())
      }}
    >
      <FormGroup>
        <Label htmlFor="imp-pass-reason">Why should they decide it?</Label>
        <Textarea
          id="imp-pass-reason"
          value={reason}
          onValueChange={setReason}
          maxLength={280}
          disabled={busy}
        />
      </FormGroup>
    </ConfirmAction>
  )
}
