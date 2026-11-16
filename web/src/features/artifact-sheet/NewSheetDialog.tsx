import { Button, FormGroup, Label, TextInput } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useRouteContext } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import { DialogShell } from '../../patterns/DialogShell'
import { KEYS as ARTIFACT_KEYS } from '../artifacts-filters/api'
import { sheetApi, sheetEditorPath, type ImportReport } from './api'
import { ImportReportView, XlsxPicker, sheetActionError } from './SheetDialogs'

function hasIssues(report: ImportReport | null | undefined): boolean {
  return Boolean(report && (report.dropped.length > 0 || report.error_cell_count > 0))
}

function sheetTitle(typed: string, file: File | null): string {
  return typed.trim() || file?.name.replace(/\.xlsx$/i, '').trim() || 'Untitled sheet'
}

export function NewSheetDialog({
  open,
  onOpenChange,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const { bootstrap } = useRouteContext({ from: '__root__' })
  const sheets = useMemo(() => sheetApi(bootstrap.csrf_token), [bootstrap.csrf_token])
  const [title, setTitle] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const [rejected, setRejected] = useState(false)
  const queryClient = useQueryClient()
  const create = useMutation({
    mutationFn: () => sheets.create(sheetTitle(title, file), file),
    onSuccess: (created) => {
      void queryClient.invalidateQueries({ queryKey: ARTIFACT_KEYS.all })
      if (!hasIssues(created.import_report)) {
        window.location.assign(sheetEditorPath(created.artifact.id))
      }
    },
    meta: { errorShownInline: true, success: { inPlace: true } },
  })
  const close = () => {
    onOpenChange(false)
    setTitle('')
    setFile(null)
    setRejected(false)
    create.reset()
  }
  const created = create.data
  if (created && hasIssues(created.import_report)) {
    return (
      <DialogShell
        open={open}
        title="Sheet created"
        body="Your sheet is ready. Some parts of the file did not come across."
        onDismiss={close}
        actions={
          <Button
            type="button"
            variant="primary"
            onClick={() => window.location.assign(sheetEditorPath(created.artifact.id))}
          >
            Open sheet
          </Button>
        }
      >
        <ImportReportView report={created.import_report} />
      </DialogShell>
    )
  }
  return (
    <DialogShell
      open={open}
      title="New sheet"
      body="A spreadsheet with formulas. Only you can open it until you share it."
      onDismiss={close}
      initialFocusId="sheet-new-title"
      dirty={title.trim() !== '' || file !== null}
      error={
        rejected
          ? 'Choose an .xlsx file.'
          : create.error
            ? sheetActionError(create.error)
            : undefined
      }
      actions={
        <>
          <Button type="button" variant="invisible" onClick={close}>
            Cancel
          </Button>
          <Button
            type="button"
            variant="primary"
            disabled={create.isPending}
            onClick={() => create.mutate()}
          >
            {create.isPending ? 'Creating…' : 'Create sheet'}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor="sheet-new-title">Title</Label>
        <TextInput
          id="sheet-new-title"
          value={title}
          placeholder={sheetTitle('', file)}
          autoComplete="off"
          onValueChange={setTitle}
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor="sheet-new-file">Start from an .xlsx file (optional)</Label>
        <XlsxPicker
          id="sheet-new-file"
          file={file}
          onFile={(next) => {
            setFile(next)
            setRejected(false)
          }}
          onRejected={() => {
            setFile(null)
            setRejected(true)
          }}
        />
      </FormGroup>
    </DialogShell>
  )
}
