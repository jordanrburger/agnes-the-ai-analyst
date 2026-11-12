import { Button, FormGroup, Label, Textarea, TextInput } from '@keboola/design'
import { useState } from 'react'
import { humanError } from '../../api/errorMessages'
import { DialogShell } from '../../patterns/DialogShell'
import type { CollectionPage } from './types'

export interface EditDetailsDialogProps {
  page: Pick<CollectionPage, 'name' | 'description' | 'slug'>
  onClose: () => void
  onSave: (body: { name?: string; description?: string }) => Promise<void>
}

export const EditDetailsDialog = ({ page, onClose, onSave }: EditDetailsDialogProps) => {
  const originalName = page.name
  const originalDescription = page.description ?? ''
  const [name, setName] = useState(originalName)
  const [description, setDescription] = useState(originalDescription)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | undefined>(undefined)

  const save = async () => {
    const body: { name?: string; description?: string } = {}
    if (name.trim() !== originalName.trim()) body.name = name.trim()
    if (description !== originalDescription) body.description = description
    if (Object.keys(body).length === 0) {
      onClose()
      return
    }
    setBusy(true)
    setError(undefined)
    try {
      await onSave(body)
      onClose()
    } catch (e) {
      setError(humanError(e) || 'Could not save the changes')
      setBusy(false)
    }
  }

  return (
    <DialogShell
      open
      title="Edit details"
      error={error}
      initialFocusId="lib-edit-name"
      onDismiss={busy ? () => {} : onClose}
      actions={
        <>
          <Button variant="invisible" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button
            disabled={busy}
            disabledReason={name.trim() === '' ? 'Enter a name.' : undefined}
            onClick={() => void save()}
          >
            {busy ? 'Saving…' : 'Save changes'}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor="lib-edit-name">Name</Label>
        <TextInput id="lib-edit-name" maxLength={255} value={name} onValueChange={setName} />
      </FormGroup>
      <FormGroup>
        <Label htmlFor="lib-edit-desc">Description</Label>
        <Textarea
          id="lib-edit-desc"
          minRows={3}
          maxLength={2000}
          placeholder="What is in here, and what it is good for."
          value={description}
          onValueChange={setDescription}
        />
        <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
          Shown on this page and in the Library list. Clear it to remove it.
        </p>
      </FormGroup>
      <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
        The web address stays <code>/library/{page.slug}</code> — renaming does not move it, so
        links you have already shared keep working.
      </p>
    </DialogShell>
  )
}
