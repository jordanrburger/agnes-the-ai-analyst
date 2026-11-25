import { Button, Checkbox, FormGroup, Label, TextInput } from '@keboola/design'
import { useState } from 'react'
import { DialogShell } from '../../patterns'
import { toast } from '../../patterns/toast'
import { MAX_UPLOAD_BYTES } from './attachments'
import type { ComposerAttachments } from './useComposerAttachments'
import { UploadDropZone } from './UploadDropZone'
import { DATA_ACCEPT, TABLE_ACCEPT, dataUploadError, tableNameFromFile } from './uploadCopy'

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
  const [register, setRegister] = useState(true)
  const [tableName, setTableName] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const legacyExcel = register && file !== null && file.name.toLowerCase().endsWith('.xls')
  const blocked = !file
    ? 'Choose a file first.'
    : legacyExcel
      ? "Old .xls files can't be saved as a table. Save it as .xlsx or .csv, or untick Save as queryable table."
      : undefined

  const submit = async () => {
    if (!file || legacyExcel) return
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
      title="Add data as a table"
      onDismiss={onClose}
      error={error}
      body={
        <>
          <p>
            Add a CSV, Parquet or Excel file as a table {brand} can query in this conversation. Only
            you and this conversation see it. Max 20 MB.
          </p>
          <p>Already uploaded it in another chat? Use + › From another chat instead.</p>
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
            disabledReason={blocked}
            onClick={() => void submit()}
          >
            {busy ? 'Uploading…' : 'Upload'}
          </Button>
        </>
      }
    >
      <UploadDropZone
        id="chat-data-file"
        accept={register ? TABLE_ACCEPT : DATA_ACCEPT}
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
        description="Untick to just attach the file."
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
