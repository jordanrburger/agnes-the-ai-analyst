import { Button, Checkbox, FormGroup, Label, TextInput } from '@keboola/design'
import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { DialogShell } from '../../patterns'
import { readableError, type GcResult } from './api'
import { pluralize } from '../../patterns/pluralize'

const MIN_DAYS = 7
const MAX_DAYS = 3650

export function CleanupDialog({
  collect,
  onClose,
  onDeleted,
}: {
  collect: (
    idleDays: number,
    dryRun: boolean,
    slugs?: string[],
    deleteTables?: boolean,
  ) => Promise<GcResult>
  onClose: () => void
  onDeleted: (result: GcResult) => void
}) {
  const [days, setDays] = useState('90')
  const [preview, setPreview] = useState<GcResult | null>(null)
  const [deleteTables, setDeleteTables] = useState(false)
  const idleDays = Number(days)
  const valid = Number.isInteger(idleDays) && idleDays >= MIN_DAYS && idleDays <= MAX_DAYS

  const previewRun = useMutation({
    meta: { success: { inPlace: true }, errorShownInline: true },
    mutationFn: () => collect(idleDays, true),
    onSuccess: setPreview,
  })
  const deleteRun = useMutation({
    meta: { success: { inPlace: true }, errorShownInline: true },
    mutationFn: () =>
      collect(
        preview?.idle_days ?? idleDays,
        false,
        preview?.candidates.map((app) => app.slug),
        deleteTables,
      ),
    onSuccess: onDeleted,
  })

  const count = preview?.candidates.length ?? 0
  const tableCount = preview?.candidates.reduce((sum, app) => sum + app.tables, 0) ?? 0
  const error = previewRun.isError
    ? readableError(previewRun.error)
    : deleteRun.isError
      ? readableError(deleteRun.error)
      : undefined

  return (
    <DialogShell
      open
      title="Remove unused apps"
      body="Finds apps nobody has used for a while. Nothing is deleted until you confirm the preview."
      initialFocusId="cleanup-idle-days"
      error={error}
      size="large"
      onDismiss={onClose}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="button"
            variant={preview ? 'secondary' : 'primary'}
            disabled={previewRun.isPending || deleteRun.isPending}
            disabledReason={
              valid ? undefined : `Enter a whole number of days from ${MIN_DAYS} to ${MAX_DAYS}.`
            }
            onClick={() => previewRun.mutate()}
          >
            {previewRun.isPending ? 'Looking…' : 'Preview'}
          </Button>
          {preview && count > 0 && (
            <Button
              type="button"
              variant="danger"
              disabled={deleteRun.isPending}
              onClick={() => deleteRun.mutate()}
            >
              {deleteRun.isPending ? 'Deleting…' : `Delete ${pluralize(count, 'app')}`}
            </Button>
          )}
        </>
      }
    >
      <FormGroup>
        <Label htmlFor="cleanup-idle-days">Not used for (days)</Label>
        <TextInput
          id="cleanup-idle-days"
          inputMode="numeric"
          value={days}
          onValueChange={(next) => {
            setDays(next)
            setPreview(null)
          }}
        />
        {days !== '' && !valid && (
          <FormGroup.Error>
            Enter a whole number of days from {MIN_DAYS} to {MAX_DAYS}.
          </FormGroup.Error>
        )}
      </FormGroup>
      {preview && count === 0 && <p>Nothing to clean up.</p>}
      {preview && preview.remaining > 0 && (
        <p>
          Showing the first {count}. {preview.remaining} more match; run this again after they are
          removed.
        </p>
      )}
      {preview && tableCount > 0 && (
        <Checkbox checked={deleteTables} onCheckedChange={(on) => setDeleteTables(on === true)}>
          Also delete the {pluralize(tableCount, 'table')} these apps collected. Left unchecked, the
          tables stay in the catalog.
        </Checkbox>
      )}
      {preview && count > 0 && (
        <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0">
          {preview.candidates.map((app) => (
            <li key={app.slug}>
              <strong>{app.name}</strong> · {app.owner_email} · {app.state} · {app.idle_days} days
              idle
              {app.tables > 0 && ` · ${pluralize(app.tables, 'table')}`}
            </li>
          ))}
        </ul>
      )}
    </DialogShell>
  )
}
