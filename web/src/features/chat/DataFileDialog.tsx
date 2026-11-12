import { Button, Checkbox, FormGroup, Label, TextInput } from '@keboola/design'
import { useState } from 'react'
import { DialogShell } from '../../patterns'
import { toast } from '../../patterns/toast'
import { MAX_UPLOAD_BYTES } from './attachments'
import type { ComposerAttachments } from './useComposerAttachments'
import { UploadDropZone } from './UploadDropZone'
import { DATA_ACCEPT, dataUploadError, tableNameFromFile } from './uploadCopy'

export const DataFileDialog = ({
  brand,
  attachments,
  onClose,
}: {
  brand: string
  attachments: ComposerAttachments
  onClose: () => void
}) => {
  const [file, setFile] = useState<File | null>(null)
  const [register, setRegister] = useState(false)
  const [tableName, setTableName] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const submit = async () => {
    if (!file) return
    setError('')
    setBusy(true)
    try {
      const result = await attachments.uploadFromDialog(
        file,
        'data',
        register ? { register: true, tableName } : undefined,
      )
      if (!result) return
      if (register && !result.table_name) {
        toast.warning(result.hint || 'File uploaded, but it could not be registered as a table.', {
          timeout: 9000,
        })
      } else {
        toast.success(result.hint || 'File uploaded to your workspace.', { timeout: 5000 })
      }
      onClose()
    } catch (failure: unknown) {
      setError(dataUploadError(brand, failure))
    } finally {
      setBusy(false)
    }
  }

  return (
    <DialogShell
      open
      title="Upload a data file"
      onDismiss={onClose}
      error={error}
      body={
        <>
          <p>
            CSV, Parquet, or Excel files land in your chat workspace so {brand} can read them in the
            next session. Optionally register the file as a queryable table (workspace-local, no
            admin required). Max 20 MB.
          </p>
          <p>
            This file is only available in this conversation. To reuse a file you already uploaded
            elsewhere, pick it from your previous uploads instead of uploading it again.
          </p>
        </>
      }
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="button"
            disabled={busy}
            disabledReason={file ? undefined : 'Choose a file first.'}
            onClick={() => void submit()}
          >
            {busy ? 'Uploading…' : 'Upload'}
          </Button>
        </>
      }
    >
      <UploadDropZone
        id="chat-data-file"
        accept={DATA_ACCEPT}
        maxSize={MAX_UPLOAD_BYTES}
        file={file}
        hint="CSV · Parquet · Excel · Max 20 MB"
        disabled={busy}
        onFile={(chosen) => {
          setError('')
          setFile(chosen)
          setTableName(tableNameFromFile(chosen.name))
        }}
        onRejected={setError}
      />
      <Checkbox
        checked={register}
        onCheckedChange={(on) => setRegister(on === true)}
        description="Registers the file so agnes query can reach it in-session (workspace-local, not the admin registry)."
      >
        Save as queryable table
      </Checkbox>
      {register && (
        <FormGroup>
          <Label htmlFor="chat-data-table-name">Table name (optional, defaults to filename)</Label>
          <TextInput
            id="chat-data-table-name"
            value={tableName}
            onValueChange={setTableName}
            placeholder="my_data"
          />
        </FormGroup>
      )}
    </DialogShell>
  )
}
