import { Alert, Button, FileUpload, FormGroup, Label, Select } from '@keboola/design'
import { DialogShell } from '../../patterns/DialogShell'
import { Upload } from '@keboola/design/icons'
import { useState } from 'react'
import { humanError } from '../../api/errorMessages'
import { ApiError } from '../../api/errors'
import type { CreatedCollection, LibraryClient } from './api'
import type { Entry } from './types'

export const NEW_FILE = 'new'

export interface UploadResult {
  collection: CreatedCollection
  rejected: boolean
}

export interface UploadDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  client: LibraryClient
  folders: Entry[]
  initialFiles?: File[]
  initialTarget?: string
  onUploaded: (result: UploadResult) => void
}

export function defaultName(files: File[]): string {
  const first = files[0]
  if (!first) return ''
  const base = first.name.replace(/\.[^.]+$/, '') || first.name
  return files.length === 1 ? base : `${base} + ${files.length - 1} more`
}

export function UploadDialog({
  open,
  onOpenChange,
  client,
  folders,
  initialFiles,
  initialTarget,
  onUploaded,
}: UploadDialogProps) {
  if (!open) return null
  return (
    <UploadForm
      client={client}
      folders={folders}
      initialFiles={initialFiles}
      initialTarget={initialTarget}
      onCancel={() => onOpenChange(false)}
      onUploaded={onUploaded}
    />
  )
}

function UploadForm({
  client,
  folders,
  initialFiles = [],
  initialTarget = NEW_FILE,
  onCancel,
  onUploaded,
}: {
  client: LibraryClient
  folders: Entry[]
  initialFiles?: File[]
  initialTarget?: string
  onCancel: () => void
  onUploaded: (result: UploadResult) => void
}) {
  const [files, setFiles] = useState<File[]>(initialFiles)
  const [name, setName] = useState('')
  const [target, setTarget] = useState(initialTarget)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const items = [
    { value: NEW_FILE, label: 'A new file, private to you' },
    ...folders.map((folder) => ({ value: folder.id, label: `Into the folder “${folder.name}”` })),
  ]

  const submit = async () => {
    if (files.length === 0) return setError('Choose at least one file.')
    setBusy(true)
    setError(null)
    try {
      let collection: CreatedCollection
      if (target === NEW_FILE) {
        collection = await client.createCollection(
          name.trim() || defaultName(files),
          files.length > 1,
        )
      } else {
        const folder = folders.find((f) => f.id === target)
        collection = { id: target, slug: folder?.page.slug, name: folder?.name }
      }
      const { rejected } = await client.uploadFiles(
        collection.id,
        files,
        undefined,
        target !== NEW_FILE,
      )
      onUploaded({ collection, rejected })
    } catch (err) {
      setError(
        err instanceof ApiError && err.status === 409
          ? 'You already have a folder with that name. Try another.'
          : `Could not upload: ${humanError(err)}`,
      )
      setBusy(false)
    }
  }

  return (
    <DialogShell
      open
      title="Upload files"
      body="Private to you until you share it. You can search what you upload, and so can agents you attach it to."
      onDismiss={onCancel}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onCancel}>
            Cancel
          </Button>
          <Button type="button" variant="primary" disabled={busy} onClick={() => void submit()}>
            {busy ? 'Uploading…' : 'Upload'}
          </Button>
        </>
      }
    >
      {error && <Alert variant="error">{error}</Alert>}
      <FileUpload
        multiple
        disabled={busy}
        onFilesChange={(next) => {
          setFiles(next)
          setError(null)
        }}
        className="tw:flex tw:flex-col tw:gap-2"
      >
        <FileUpload.DropZone
          id="lib-upload-drop"
          inputId="lib-upload-file"
          aria-label="Files to upload"
        >
          <Upload aria-hidden className="tw:size-8 tw:text-muted-foreground" />
          <p className="tw:m-0 tw:text-sm">
            <strong>Drop files here</strong> or click to choose
          </p>
        </FileUpload.DropZone>
        <FileUpload.FileList
          files={files}
          onRemove={(_file, index) => setFiles(files.filter((_f, i) => i !== index))}
        />
      </FileUpload>
      {folders.length > 0 && (
        <FormGroup>
          <Label htmlFor="lib-upload-target">Where it goes</Label>
          <Select id="lib-upload-target" items={items} value={target} onValueChange={setTarget} />
        </FormGroup>
      )}
      {target === NEW_FILE && (
        <FormGroup>
          <Label htmlFor="lib-upload-name">Name (optional)</Label>
          <FormGroup.TextInput
            id="lib-upload-name"
            autoComplete="off"
            placeholder={defaultName(files) || 'Defaults to the file name'}
            value={name}
            onValueChange={setName}
          />
          <FormGroup.Help>
            One file stays on its own. Several are grouped in a folder with this name.
          </FormGroup.Help>
        </FormGroup>
      )}
    </DialogShell>
  )
}
