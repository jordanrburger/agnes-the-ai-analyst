import { Alert, Button, FileUpload, FormGroup, Label } from '@keboola/design'
import { Upload } from '@keboola/design/icons'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { humanError } from '../../api/errorMessages'
import { DialogShell } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import { PEOPLE_KEY } from '../people/api'
import { ADMIN_DIRECTORY_KEY, importSource } from './api'
import { ImportFileError, importBody } from './importFile'

const SOURCE_PATTERN = /^(?!admin$)(?!sync:)[A-Za-z0-9_-]{1,64}$/

export function ImportDialog({ onClose }: { onClose: () => void }) {
  const queryClient = useQueryClient()
  const [file, setFile] = useState<File | null>(null)
  const [source, setSource] = useState('hr')
  const [error, setError] = useState<string | null>(null)
  const run = useMutation({
    mutationFn: async () => {
      if (!file) throw new ImportFileError('Choose a CSV or JSON file.')
      if (!SOURCE_PATTERN.test(source.trim()))
        throw new ImportFileError(
          'Name the source with letters, digits, hyphens or underscores, such as hr. The names admin and sync: are taken by Agnes.',
        )
      return importSource(source.trim(), importBody(file.name, await file.text(), new Date()))
    },
    meta: { success: { inPlace: true } },
    onSuccess: (result) => {
      toast.success(
        `Imported ${pluralize(result.row_count, 'person', 'people')} into ${result.source}; ${pluralize(result.unmatched_count, 'person', 'people')} without an account.`,
      )
      void queryClient.invalidateQueries({ queryKey: ADMIN_DIRECTORY_KEY })
      void queryClient.invalidateQueries({ queryKey: PEOPLE_KEY })
      onClose()
    },
    onError: (failure) =>
      setError(failure instanceof ImportFileError ? failure.message : humanError(failure)),
  })
  return (
    <DialogShell
      open
      title="Import a file"
      body="A CSV with a header line (email, name, unit, unit_path, manager_email, title) or the same rows as JSON. It replaces what this source held before; admin edits stay."
      onDismiss={onClose}
      dirty={file !== null}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="button"
            variant="primary"
            disabled={run.isPending}
            onClick={() => {
              setError(null)
              run.mutate()
            }}
          >
            {run.isPending ? 'Importing…' : 'Import'}
          </Button>
        </>
      }
    >
      {error && <Alert variant="error">{error}</Alert>}
      <FileUpload
        disabled={run.isPending}
        accept={{ 'text/csv': ['.csv'], 'application/json': ['.json'] }}
        onFilesChange={(next) => {
          setFile(next[0] ?? null)
          setError(null)
        }}
      >
        <FileUpload.DropZone
          id="dir-import-drop"
          inputId="dir-import-file"
          aria-label="File to import"
        >
          <Upload aria-hidden size={32} />
          Drop a file here or click to choose
        </FileUpload.DropZone>
        <FileUpload.FileList files={file ? [file] : []} onRemove={() => setFile(null)} />
      </FileUpload>
      <FormGroup>
        <Label htmlFor="dir-import-source">Source</Label>
        <FormGroup.TextInput
          id="dir-import-source"
          autoComplete="off"
          value={source}
          onValueChange={setSource}
        />
        <FormGroup.Help>
          Importing again under the same name replaces that source; another name adds a source.
        </FormGroup.Help>
      </FormGroup>
    </DialogShell>
  )
}
