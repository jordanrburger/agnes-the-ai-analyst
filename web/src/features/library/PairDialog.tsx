import { Alert, Button, Checkbox, FormGroup, Label } from '@keboola/design'
import { DialogShell } from '../../patterns/DialogShell'
import { useState } from 'react'
import { ApiError } from '../../api/errors'
import type { CreatedCollection, LibraryClient } from './api'
import { fileIdOf, sourceIdOf, type Entry } from './types'

export interface PairResult {
  collection: CreatedCollection
  failed: boolean
}

export interface PairDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  client: LibraryClient
  seeds: Entry[]
  candidates: Entry[]
  onCreated: (result: PairResult) => void
}

export const fileLabel = (entry: Entry) => entry.page.file_name || entry.name

export function folderNameFor(files: Entry[]): string {
  const first = files[0]
  if (!first) return 'New folder'
  const base = fileLabel(first).replace(/\.[^.]+$/, '') || fileLabel(first)
  return files.length > 1 ? `${base} + ${files.length - 1} more` : base
}

export function PairDialog(props: PairDialogProps) {
  return props.open ? <PairForm {...props} /> : null
}

function PairForm({ client, seeds, candidates, onOpenChange, onCreated }: PairDialogProps) {
  const seedKeys = seeds.map((s) => s.key)
  const options = [...seeds, ...candidates.filter((c) => !seedKeys.includes(c.key))]
  const [picked, setPicked] = useState<ReadonlySet<string>>(new Set(seedKeys))
  const [name, setName] = useState(folderNameFor(seeds))
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const chosen = options.filter((o) => picked.has(o.key))
  const anyShared = chosen.some((o) => o.page.visibility !== 'private')
  const title =
    seeds.length > 1
      ? `Put these ${seeds.length} files in a new folder`
      : 'Put this file in a new folder'

  const toggle = (key: string, on: boolean) =>
    setPicked((prev) => {
      const next = new Set(prev)
      if (on) next.add(key)
      else next.delete(key)
      return next
    })

  const submit = async () => {
    if (!name.trim()) return setError('Give the folder a name.')
    if (chosen.length < 2) return setError('Pick at least two files.')
    setBusy(true)
    setError(null)
    let collection: CreatedCollection | null = null
    try {
      collection = await client.createCollection(name.trim(), true)
      for (const file of chosen) {
        await client.moveFile(sourceIdOf(file), fileIdOf(file), collection.id)
      }
      onCreated({ collection, failed: false })
    } catch (err) {
      if (collection) return onCreated({ collection, failed: true })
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
      title={title}
      body="The files move into the new folder. Nothing is copied or deleted."
      onDismiss={() => onOpenChange(false)}
      initialFocusId="lib-pair-name"
      actions={
        <>
          <Button type="button" variant="invisible" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            type="button"
            variant="primary"
            disabled={busy}
            disabledReason={chosen.length < 2 ? 'Pick at least two items.' : undefined}
            onClick={() => void submit()}
          >
            {busy ? 'Creating…' : 'Create folder'}
          </Button>
        </>
      }
    >
      {error && <Alert variant="error">{error}</Alert>}
      <FormGroup>
        <Label htmlFor="lib-pair-name">Folder name</Label>
        <FormGroup.TextInput
          id="lib-pair-name"
          autoComplete="off"
          value={name}
          onValueChange={setName}
        />
      </FormGroup>
      <fieldset className="tw:m-0 tw:flex tw:flex-col tw:gap-2 tw:border-0 tw:p-0">
        <legend className="tw:mb-1 tw:text-sm tw:font-medium">Files</legend>
        {options.map((option) => (
          <div key={option.key} className="tw:flex tw:items-center tw:gap-2">
            <Checkbox
              id={`lib-pair-${option.key}`}
              checked={picked.has(option.key)}
              onCheckedChange={(on) => toggle(option.key, on === true)}
            />
            <Label htmlFor={`lib-pair-${option.key}`}>{fileLabel(option)}</Label>
          </div>
        ))}
      </fieldset>
      {anyShared && (
        <Alert variant="warning">
          One of these is shared. The new folder starts private, so anyone it is shared with loses
          access until you share it again.
        </Alert>
      )}
    </DialogShell>
  )
}
