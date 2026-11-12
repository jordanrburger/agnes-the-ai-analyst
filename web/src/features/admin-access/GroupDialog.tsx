import { Button, Checkbox, FormGroup, Label, Textarea, TextInput } from '@keboola/design'
import { useEffect, useId, useState } from 'react'
import { DialogShell } from '../../patterns/DialogShell'
import { OWNED_TERM } from './groups'

export interface GroupDialogProps {
  open: boolean
  mode: 'create' | 'rename'
  initial: { name: string; description: string }
  nameLocked?: boolean
  offerOwned?: boolean
  onSave: (values: { name: string; description: string; owned: boolean }) => Promise<void>
  onClose: () => void
}

export function GroupDialog({
  open,
  mode,
  initial,
  nameLocked,
  offerOwned,
  onSave,
  onClose,
}: GroupDialogProps) {
  const nameId = useId()
  const descriptionId = useId()
  const [name, setName] = useState(initial.name)
  const [description, setDescription] = useState(initial.description)
  const [owned, setOwned] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | undefined>()

  useEffect(() => {
    if (!open) return
    setName(initial.name)
    setDescription(initial.description)
    setOwned(false)
    setError(undefined)
  }, [open, initial.name, initial.description])

  const save = async () => {
    if (busy || name.trim() === '') return
    setBusy(true)
    setError(undefined)
    try {
      await onSave({ name: name.trim(), description: description.trim(), owned })
      onClose()
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure))
    } finally {
      setBusy(false)
    }
  }

  return (
    <DialogShell
      open={open}
      title={mode === 'create' ? 'New group' : 'Edit group'}
      error={error}
      initialFocusId={nameLocked ? descriptionId : nameId}
      onDismiss={busy ? () => {} : onClose}
      actions={
        <>
          <Button variant="invisible" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button
            disabled={busy}
            disabledReason={name.trim() === '' ? 'Enter a group name.' : undefined}
            onClick={() => void save()}
          >
            {busy ? 'Saving…' : mode === 'create' ? 'Create group' : 'Save'}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor={nameId}>Name</Label>
        <TextInput
          id={nameId}
          value={name}
          disabled={nameLocked}
          onValueChange={setName}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && !event.nativeEvent.isComposing) {
              event.preventDefault()
              void save()
            }
          }}
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor={descriptionId}>Description</Label>
        <Textarea
          id={descriptionId}
          minRows={2}
          maxRows={5}
          value={description}
          onValueChange={setDescription}
        />
      </FormGroup>
      {offerOwned && mode === 'create' ? (
        <Checkbox
          checked={owned}
          disabled={busy}
          description="Only you change this group; other admins must confirm a change."
          onCheckedChange={(checked: boolean) => setOwned(checked)}
        >
          {OWNED_TERM}
        </Checkbox>
      ) : null}
    </DialogShell>
  )
}
