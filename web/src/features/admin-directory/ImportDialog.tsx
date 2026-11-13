import { Alert, Button, FileUpload, FormGroup, Label } from '@keboola/design'
import { Upload } from '@keboola/design/icons'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { DialogShell, FactList, type Fact } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import { PEOPLE_KEY } from '../people/api'
import {
  ADMIN_DIRECTORY_KEY,
  directoryFailure,
  importSource,
  previewImport,
  type DirectoryImportDryRun,
} from './api'
import { ImportFileError, importBody, type ImportBody } from './importFile'
import { importOutcome, namedPeople } from './importSummary'

const SOURCE_PATTERN = /^(?!admin$)(?!sync:)[A-Za-z0-9_-]{1,64}$/
const LISTED = 200

interface Review {
  source: string
  body: ImportBody
  preview: DirectoryImportDryRun
}

function people(count: number): string {
  return pluralize(count, 'person', 'people')
}

function reviewFacts(preview: DirectoryImportDryRun): Fact[] {
  const named = (count: number, emails: readonly string[]) =>
    count > 0 ? `${people(count)}: ${namedPeople(emails, count, LISTED)}` : 'Nobody'
  const facts: Fact[] = [
    { label: 'Added', value: named(preview.would_add, preview.would_add_emails) },
    { label: 'Removed', value: named(preview.would_remove, preview.would_remove_emails) },
    { label: 'Kept', value: people(preview.would_keep) },
  ]
  if (preview.unmatched_count > 0)
    facts.push({ label: 'Without an account', value: people(preview.unmatched_count) })
  return facts
}

export function ImportDialog({ onClose }: { onClose: () => void }) {
  const queryClient = useQueryClient()
  const [file, setFile] = useState<File | null>(null)
  const [source, setSource] = useState('hr')
  const [error, setError] = useState<string | null>(null)
  const [review, setReview] = useState<Review | null>(null)

  const fail = (failure: unknown) =>
    setError(failure instanceof ImportFileError ? failure.message : directoryFailure(failure))

  const check = useMutation({
    mutationFn: async (): Promise<Review> => {
      if (!file) throw new ImportFileError('Choose a CSV or JSON file.')
      const name = source.trim()
      if (!SOURCE_PATTERN.test(name))
        throw new ImportFileError(
          'Name the source with letters, digits, hyphens or underscores, such as hr. The names admin and sync: are taken by Agnes.',
        )
      const body = importBody(file.name, await file.text(), new Date())
      return { source: name, body, preview: await previewImport(name, body) }
    },
    meta: { success: { inPlace: true }, errorShownInline: true },
    onSuccess: setReview,
    onError: fail,
  })

  const run = useMutation({
    mutationFn: (current: Review) => importSource(current.source, current.body),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onSuccess: (result) => {
      toast.success(importOutcome(result))
      void queryClient.invalidateQueries({ queryKey: ADMIN_DIRECTORY_KEY })
      void queryClient.invalidateQueries({ queryKey: PEOPLE_KEY })
      onClose()
    },
    onError: fail,
  })

  const busy = check.isPending || run.isPending

  if (review) {
    const { preview } = review
    return (
      <DialogShell
        open
        title={`Replace ${review.source}?`}
        body={`Importing replaces everything ${review.source} held before. Admin edits stay. Nothing is written until you confirm.`}
        onDismiss={onClose}
        dirty
        error={error ?? undefined}
        actions={
          <>
            <Button type="button" variant="invisible" disabled={run.isPending} onClick={onClose}>
              Cancel
            </Button>
            <Button
              type="button"
              variant={preview.would_remove > 0 ? 'danger' : 'primary'}
              disabled={run.isPending}
              onClick={() => {
                setError(null)
                run.mutate(review)
              }}
            >
              {run.isPending ? 'Importing…' : `Replace ${review.source}`}
            </Button>
          </>
        }
      >
        <FactList
          layout="properties"
          wrapLabels
          label="What the import changes"
          facts={reviewFacts(preview)}
        />
      </DialogShell>
    )
  }

  return (
    <DialogShell
      open
      title="Import a file"
      body="A CSV with a header line (email, name, unit, unit_path, manager_email, title) or the same rows as JSON. It replaces what this source held before; admin edits stay. You see who is added and removed before anything is written."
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
            disabled={busy}
            onClick={() => {
              setError(null)
              check.mutate()
            }}
          >
            {check.isPending ? 'Checking…' : 'Review import'}
          </Button>
        </>
      }
    >
      {error && <Alert variant="error">{error}</Alert>}
      <FileUpload
        disabled={busy}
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
