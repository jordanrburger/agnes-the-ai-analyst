import { Button, FormGroup, Label, TextInput } from '@keboola/design'
import { useEffect, useId, useState } from 'react'
import { DialogShell } from '../../patterns/DialogShell'

const TASK_NAME = /^[a-z][a-z0-9-]{0,63}$/

export function TeachDialog({
  open,
  busy,
  error,
  onCancel,
  onSave,
}: {
  open: boolean
  busy: boolean
  error?: string
  onCancel: () => void
  onSave: (name: string) => void
}) {
  const nameId = useId()
  const [name, setName] = useState('')
  useEffect(() => {
    if (open) setName('')
  }, [open])
  const trimmed = name.trim()
  const reason = TASK_NAME.test(trimmed)
    ? undefined
    : 'Use lowercase letters, digits and dashes, starting with a letter.'
  return (
    <DialogShell
      open={open}
      title="Save the taught task"
      body="The steps become a private draft skill in your Library. Test it, then publish it like any skill."
      initialFocusId={nameId}
      error={error}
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
            onClick={() => onSave(trimmed)}
          >
            {busy ? 'Saving…' : 'Save task'}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor={nameId}>Task name</Label>
        <TextInput id={nameId} value={name} maxLength={64} onValueChange={setName} />
      </FormGroup>
    </DialogShell>
  )
}
