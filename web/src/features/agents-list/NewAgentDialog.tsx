import { Button, FormGroup, Label, TextInput } from '@keboola/design'
import { useEffect, useId, useState, type FormEvent } from 'react'
import { DialogShell } from '../../patterns/DialogShell'

export interface NewAgentDialogProps {
  open: boolean
  busy: boolean
  problem: string | null
  onCancel: () => void
  onCreate: (name: string) => void
  onTemplates: () => void
}

export function NewAgentDialog({
  open,
  busy,
  problem,
  onCancel,
  onCreate,
  onTemplates,
}: NewAgentDialogProps) {
  const nameId = useId()
  const hintId = useId()
  const [name, setName] = useState('')
  useEffect(() => {
    if (open) setName('')
  }, [open])
  const submit = (e?: FormEvent) => {
    e?.preventDefault()
    if (!busy) onCreate(name.trim())
  }
  return (
    <DialogShell
      open={open}
      title="New agent"
      initialFocusId={nameId}
      onDismiss={onCancel}
      actions={
        <>
          <Button variant="invisible" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button variant="secondary" onClick={onTemplates} disabled={busy}>
            Start from a template
          </Button>
          <Button onClick={() => submit()} disabled={busy}>
            {busy ? 'Creating…' : 'Create'}
          </Button>
        </>
      }
    >
      <form onSubmit={submit}>
        <FormGroup>
          <Label htmlFor={nameId}>Name it</Label>
          <TextInput
            id={nameId}
            value={name}
            maxLength={120}
            placeholder="e.g. Pipeline Watch"
            aria-describedby={hintId}
            aria-invalid={problem ? true : undefined}
            onValueChange={setName}
          />
          {problem ? (
            <p id={hintId} className="agents-save-template__error" role="alert">
              {problem}
            </p>
          ) : (
            <p id={hintId} className="agents-save-template__note">
              Enter creates it. Then tell the agent what to do in its chat.
            </p>
          )}
        </FormGroup>
      </form>
    </DialogShell>
  )
}
