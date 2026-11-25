import { Button, FormGroup, Label, TextInput } from '@keboola/design'
import { useEffect, useId, useState } from 'react'
import { DialogShell } from '../../patterns/DialogShell'

export const COMPUTER_NAME_MAX = 80

export function NewComputerDialog({
  open,
  busy,
  taken,
  onCancel,
  onCreate,
}: {
  open: boolean
  busy: boolean
  taken: readonly string[]
  onCancel: () => void
  onCreate: (name: string) => void
}) {
  const nameId = useId()
  const [name, setName] = useState('')
  useEffect(() => {
    if (open) setName('')
  }, [open])
  const trimmed = name.trim()
  const clash = taken.some((existing) => existing.trim().toLowerCase() === trimmed.toLowerCase())
  const reason = !trimmed
    ? 'Give the computer a name.'
    : clash
      ? 'You already have a computer with that name.'
      : undefined
  return (
    <DialogShell
      open={open}
      title="New computer"
      body="A computer of its own for your agents: its own files, browser and Docker. It keeps them while it sleeps."
      initialFocusId={nameId}
      onDismiss={onCancel}
      dirty={trimmed.length > 0}
      actions={
        <>
          <Button variant="invisible" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button
            variant="primary"
            disabled={busy}
            disabledReason={reason}
            onClick={() => onCreate(trimmed)}
          >
            {busy ? 'Creating…' : 'Create computer'}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor={nameId}>Name</Label>
        <TextInput id={nameId} value={name} maxLength={COMPUTER_NAME_MAX} onValueChange={setName} />
      </FormGroup>
    </DialogShell>
  )
}
