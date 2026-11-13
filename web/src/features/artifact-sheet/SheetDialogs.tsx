import { Button, FileUpload, FormGroup, Label, Select } from '@keboola/design'
import { Upload } from '@keboola/design/icons'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { humanError } from '../../api/errorMessages'
import { ApiError } from '../../api/errors'
import type { ArtifactDetailApi } from '../artifact-detail/api'
import { Note, ResultDialog, StateView } from '../../patterns'
import { AppLink } from '../../patterns/AppLink'
import { DialogShell } from '../../patterns/DialogShell'
import { pluralize } from '../../patterns/pluralize'
import {
  sheetErrorCode,
  sheetErrorDetail,
  type ImportReport,
  type SheetApi,
  type SheetPublished,
} from './api'
import { DROPPED_FEATURES, editorsLine, type SheetEditors } from './sheetArtifact'
import {
  NOTICES,
  PublishAttempt,
  SyncInterrupted,
  type SheetModel,
  type SheetSync,
} from './sheetSync'

const XLSX_ACCEPT = {
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': ['.xlsx'],
}
const SHOWN_ERROR_CELLS = 10

export function sheetActionError(error: unknown): string {
  if (error instanceof SyncInterrupted) {
    return error.reason === 'conflict'
      ? NOTICES.conflict
      : 'The sheet cannot be saved right now, so nothing was changed.'
  }
  if (error instanceof ApiError && error.status === 503) {
    return 'The sheet engine is busy or being updated. Try again in a moment.'
  }
  const code = sheetErrorCode(error)
  if (code === 'publish_in_progress') {
    return 'This revision is being published right now. Wait a moment, then try again.'
  }
  if (code === 'artifact_sheets_disabled') {
    return 'Editing sheets was turned off on this instance.'
  }
  return humanError(error)
}

export function ImportReportView({ report }: { report: ImportReport | null | undefined }) {
  if (!report) return null
  const dropped = report.dropped.map((key) => DROPPED_FEATURES[key] ?? key)
  if (dropped.length === 0 && report.error_cell_count === 0) {
    return <Note tone="neutral">Everything in the file came across.</Note>
  }
  const cells = report.error_cells
    .slice(0, SHOWN_ERROR_CELLS)
    .map((cell) => `${cell.sheet}!${cell.cell} (${cell.error})`)
  return (
    <Note tone="warn" heading="Some parts of the file did not come across">
      {dropped.length > 0 && <p>Left out: {dropped.join(', ')}.</p>}
      {report.error_cell_count > 0 && (
        <p>
          {pluralize(report.error_cell_count, 'cell')} with an error: {cells.join(', ')}
          {report.error_cell_count > cells.length ? ', …' : ''}
        </p>
      )}
    </Note>
  )
}

export function XlsxPicker({
  id,
  file,
  onFile,
  onRejected,
}: {
  id: string
  file: File | null
  onFile: (file: File | null) => void
  onRejected: () => void
}) {
  return (
    <FileUpload
      accept={XLSX_ACCEPT}
      multiple={false}
      maxFiles={1}
      onFilesChange={(files) => onFile(files[0] ?? null)}
      onFilesRejected={onRejected}
      className="tw:flex tw:flex-col tw:gap-2"
    >
      <FileUpload.DropZone id={`${id}-drop`} inputId={id} aria-label="Workbook (.xlsx)">
        <Upload aria-hidden className="tw:size-8 tw:text-muted-foreground" />
        <p className="tw:m-0 tw:text-sm">
          <strong>Drop an .xlsx file here</strong> or click to choose
        </p>
      </FileUpload.DropZone>
      <FileUpload.FileList files={file ? [file] : []} onRemove={() => onFile(null)} />
    </FileUpload>
  )
}

export function PublishSheetDialog<M extends SheetModel>({
  artifactId,
  sync,
  sheets,
  editors,
  onClose,
}: {
  artifactId: string
  sync: SheetSync<M>
  sheets: SheetApi
  editors: SheetEditors
  onClose: () => void
}) {
  const [ready, setReady] = useState<{ revision: number } | null>(null)
  const [waitError, setWaitError] = useState<unknown>(null)
  const [attempt] = useState(
    () =>
      new PublishAttempt(sync, (at) =>
        sheets.publish(artifactId, { expected_revision: at.revision, generation: at.generation }),
      ),
  )
  useEffect(() => {
    let live = true
    sync
      .settle()
      .then((at) => {
        if (live) setReady({ revision: at.revision })
      })
      .catch((error: unknown) => {
        if (live) setWaitError(error)
      })
    return () => {
      live = false
    }
  }, [sync])
  const publish = useMutation({
    mutationFn: async (rebaseFirst: boolean): Promise<SheetPublished> => {
      if (rebaseFirst) {
        attempt.forget()
        await sync.hold(
          (at) =>
            sheets.rebase(artifactId, {
              expected_revision: at.revision,
              generation: at.generation,
            }),
          'reload',
        )
      }
      return attempt.run()
    },
    meta: { errorShownInline: true, success: { inPlace: true } },
  })
  if (publish.data) {
    const done = publish.data
    return (
      <DialogShell
        open
        title="Published"
        body={
          done.reader_visible
            ? `Version ${done.version} is live.`
            : `Version ${done.version} is saved, but readers still see the version pinned in the artifact settings.`
        }
        onDismiss={onClose}
        actions={
          <>
            <Button type="button" variant="invisible" onClick={onClose}>
              Keep editing
            </Button>
            <Button asChild variant="primary">
              <AppLink href={`/artifacts/${encodeURIComponent(artifactId)}`}>Open artifact</AppLink>
            </Button>
          </>
        }
      />
    )
  }
  const behind = sheetErrorCode(publish.error) === 'base_not_head'
  const retrying = publish.isPending ? null : attempt.target()
  const latest = sheetErrorDetail(publish.error).latest_version
  const error = waitError
    ? sheetActionError(waitError)
    : publish.error && !behind
      ? sheetActionError(publish.error)
      : undefined
  return (
    <DialogShell
      open
      title="Publish sheet"
      body="Publishes the saved draft as a new version. People with the link see it right away."
      onDismiss={onClose}
      error={error}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          {behind ? (
            <Button
              type="button"
              variant="primary"
              disabled={publish.isPending}
              onClick={() => publish.mutate(true)}
            >
              {publish.isPending ? 'Publishing…' : 'Publish on top of the newest version'}
            </Button>
          ) : (
            <Button
              type="button"
              variant="primary"
              disabled={publish.isPending}
              disabledReason={
                waitError
                  ? 'The draft could not be saved, so it cannot be published.'
                  : !ready
                    ? 'Waiting for your last edit to save.'
                    : undefined
              }
              onClick={() => ready && !waitError && publish.mutate(false)}
            >
              {publish.isPending ? 'Publishing…' : retrying ? 'Try again' : 'Publish'}
            </Button>
          )}
        </>
      }
    >
      {!ready && !waitError && <StateView state="loading" message="Saving your last edit" />}
      <p className="tw:m-0 tw:text-sm">
        Everyone who can edit this sheet works on the same draft and can publish it:{' '}
        {editorsLine(editors)}.
      </p>
      {retrying && (
        <p className="tw:m-0 tw:text-sm">
          Trying again publishes revision {retrying.revision}, the one you chose to publish. To
          publish later edits, close this dialog and publish again.
        </p>
      )}
      {behind && (
        <Note tone="warn" heading="A newer version was published">
          {typeof latest === 'number'
            ? `Version ${latest} was published after this draft started. Your draft stays as it is and is published on top of version ${latest}.`
            : 'Another version was published after this draft started. Your draft stays as it is and is published on top of the newest version.'}
        </Note>
      )}
    </DialogShell>
  )
}

export function ImportSheetDialog<M extends SheetModel>({
  artifactId,
  sync,
  sheets,
  onClose,
}: {
  artifactId: string
  sync: SheetSync<M>
  sheets: SheetApi
  onClose: () => void
}) {
  const [file, setFile] = useState<File | null>(null)
  const [rejected, setRejected] = useState(false)
  const replace = useMutation({
    mutationFn: (chosen: File) =>
      sync.hold(
        (at) =>
          sheets.importXlsx(artifactId, chosen, {
            expectedRevision: at.revision,
            generation: at.generation,
          }),
        'reload',
      ),
    meta: { errorShownInline: true, success: { inPlace: true } },
  })
  if (replace.data) {
    return (
      <ResultDialog title="Workbook imported" closeLabel="Done" onClose={onClose}>
        <p className="tw:m-0 tw:text-sm">The draft now holds the imported workbook.</p>
        <ImportReportView report={replace.data.import_report} />
      </ResultDialog>
    )
  }
  return (
    <DialogShell
      open
      title="Import xlsx"
      body="Replaces the whole draft with the workbook in the file, for everyone who edits this sheet. Unpublished changes are lost. Charts, comments, pivot tables and data validation do not come across."
      onDismiss={onClose}
      dirty={file !== null}
      error={
        rejected
          ? 'Choose an .xlsx file.'
          : replace.error
            ? sheetActionError(replace.error)
            : undefined
      }
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="button"
            variant="danger"
            disabled={replace.isPending}
            disabledReason={file ? undefined : 'Choose an .xlsx file first.'}
            onClick={() => file && replace.mutate(file)}
          >
            {replace.isPending ? 'Importing…' : 'Import'}
          </Button>
        </>
      }
    >
      <XlsxPicker
        id="sheet-import-file"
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
    </DialogShell>
  )
}

export function ResetSheetDialog<M extends SheetModel>({
  artifactId,
  sync,
  sheets,
  detail,
  onClose,
}: {
  artifactId: string
  sync: SheetSync<M>
  sheets: SheetApi
  detail: ArtifactDetailApi
  onClose: () => void
}) {
  const versions = useQuery({
    queryKey: ['artifact-sheet', artifactId, 'versions'],
    queryFn: () => detail.versions(artifactId),
  })
  const live = (versions.data?.data ?? [])
    .filter((version) => version.state === 'live')
    .map((version) => version.number)
    .sort((a, b) => b - a)
  const [chosen, setChosen] = useState<string | null>(null)
  const target = chosen ?? (live[0] !== undefined ? String(live[0]) : null)
  const reset = useMutation({
    mutationFn: (toVersion: number) =>
      sync.hold(
        (at) =>
          sheets.reset(artifactId, {
            to_version: toVersion,
            expected_revision: at.revision,
            generation: at.generation,
          }),
        'reload',
      ),
    onSuccess: onClose,
    meta: { errorShownInline: true, success: { inPlace: true } },
  })
  return (
    <DialogShell
      open
      title="Reset to a version"
      body={
        target
          ? `Replaces the Sheet draft with version ${target} for everyone who edits this sheet. Everyone's unpublished changes are lost and cannot be recovered. Published versions stay.`
          : "Replaces the Sheet draft with a published version for everyone who edits this sheet. Everyone's unpublished changes are lost and cannot be recovered. Published versions stay."
      }
      onDismiss={onClose}
      initialFocusId="sheet-reset-version"
      error={reset.error ? sheetActionError(reset.error) : undefined}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="button"
            variant="danger"
            disabled={reset.isPending}
            disabledReason={
              target
                ? undefined
                : versions.isError
                  ? 'The published versions could not be loaded.'
                  : versions.isPending
                    ? 'Finding published versions.'
                    : 'There is no published version to reset to.'
            }
            onClick={() => target && reset.mutate(Number(target))}
          >
            {reset.isPending ? 'Resetting…' : target ? `Reset to version ${target}` : 'Reset draft'}
          </Button>
        </>
      }
    >
      {versions.isPending ? (
        <StateView state="loading" message="Finding published versions" />
      ) : versions.isError ? (
        <StateView
          state="failed"
          message={humanError(versions.error)}
          action={
            <Button type="button" variant="secondary" onClick={() => void versions.refetch()}>
              Try again
            </Button>
          }
        />
      ) : live.length === 0 ? (
        <Note tone="neutral">This sheet has no published version to go back to.</Note>
      ) : (
        <FormGroup>
          <Label htmlFor="sheet-reset-version">Version</Label>
          <Select
            id="sheet-reset-version"
            items={live.map((number) => ({ value: String(number), label: `Version ${number}` }))}
            value={target ?? undefined}
            onValueChange={(next) => setChosen(next)}
          />
        </FormGroup>
      )}
    </DialogShell>
  )
}
