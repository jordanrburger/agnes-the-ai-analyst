import { Button, FormGroup, Label, Select } from '@keboola/design'
import { DialogShell } from '../../patterns/DialogShell'
import { useState } from 'react'
import { sourceIdOf, type Entry } from './types'

export const NEW_FOLDER = '__new__'

export interface MoveToFolderDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  files: Entry[]
  folders: Entry[]
  canCreate: boolean
  onMove: (files: Entry[], folder: Entry) => Promise<boolean>
  onNewFolder: (files: Entry[]) => void
}

export function MoveToFolderDialog(props: MoveToFolderDialogProps) {
  return props.open ? <MoveForm {...props} /> : null
}

function MoveForm({
  files,
  folders,
  canCreate,
  onOpenChange,
  onMove,
  onNewFolder,
}: MoveToFolderDialogProps) {
  const targets = folders.filter((folder) => files.some((file) => folder.id !== sourceIdOf(file)))
  const [choice, setChoice] = useState(targets[0]?.id ?? (canCreate ? NEW_FOLDER : ''))
  const [busy, setBusy] = useState(false)
  const items = [
    ...targets.map((folder) => ({ value: folder.id, label: folder.name })),
    ...(canCreate ? [{ value: NEW_FOLDER, label: 'New folder…' }] : []),
  ]
  const subject = files.length === 1 ? (files[0]?.name ?? 'this file') : `${files.length} files`

  const submit = async () => {
    if (choice === NEW_FOLDER) {
      onOpenChange(false)
      onNewFolder(files)
      return
    }
    const folder = targets.find((f) => f.id === choice)
    if (!folder) return
    setBusy(true)
    const moved = await onMove(files, folder)
    setBusy(false)
    if (moved) onOpenChange(false)
  }

  return (
    <DialogShell
      open
      title={`Move ${subject} to a folder`}
      body={canCreate ? 'Pick a folder, or start a new one.' : 'Pick a folder.'}
      onDismiss={() => onOpenChange(false)}
      initialFocusId={items.length > 0 ? 'lib-move-target' : undefined}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            type="button"
            variant="primary"
            disabled={busy}
            disabledReason={items.length === 0 ? 'Nothing selected to move.' : undefined}
            onClick={() => void submit()}
          >
            {choice === NEW_FOLDER ? 'Next' : busy ? 'Moving…' : 'Move'}
          </Button>
        </>
      }
    >
      {items.length === 0 ? (
        <p className="tw:m-0 tw:text-sm">There is no other folder to move into yet.</p>
      ) : (
        <FormGroup>
          <Label htmlFor="lib-move-target">Folder</Label>
          <Select id="lib-move-target" items={items} value={choice} onValueChange={setChoice} />
        </FormGroup>
      )}
    </DialogShell>
  )
}
