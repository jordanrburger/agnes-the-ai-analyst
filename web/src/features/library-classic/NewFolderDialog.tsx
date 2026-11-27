import { Alert, Button, FormGroup, Label } from '@keboola/design'
import { DialogShell } from '../../patterns/DialogShell'
import { useState } from 'react'
import { ApiError } from '../../api/errors'
import type { CreatedCollection, LibraryClient } from './api'

export interface NewFolderDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  client: LibraryClient
  onCreated: (collection: CreatedCollection) => void
}

export function NewFolderDialog(props: NewFolderDialogProps) {
  return props.open ? <NewFolderForm {...props} /> : null
}

function NewFolderForm({ client, onOpenChange, onCreated }: NewFolderDialogProps) {
  const [name, setName] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const submit = async () => {
    if (!name.trim()) return setError('Give the folder a name.')
    setBusy(true)
    setError(null)
    try {
      onCreated(await client.createCollection(name.trim(), true))
    } catch (err) {
      setBusy(false)
      setError(
        err instanceof ApiError && err.status === 409
          ? 'You already have a folder with that name. Try another.'
          : `Could not create the folder: ${err instanceof Error ? err.message : String(err)}`,
      )
    }
  }
  return (
    <DialogShell
      open
      title="New folder"
      body="Private to you until you share it. Drop files on it afterwards, or use Move to folder… on a file."
      onDismiss={() => onOpenChange(false)}
      initialFocusId="lib-folder-name"
      actions={
        <>
          <Button type="button" variant="invisible" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button type="button" variant="primary" disabled={busy} onClick={() => void submit()}>
            {busy ? 'Creating…' : 'Create folder'}
          </Button>
        </>
      }
    >
      {error && <Alert variant="error">{error}</Alert>}
      <FormGroup>
        <Label htmlFor="lib-folder-name">Folder name</Label>
        <FormGroup.TextInput
          id="lib-folder-name"
          autoComplete="off"
          value={name}
          onValueChange={setName}
        />
      </FormGroup>
    </DialogShell>
  )
}
