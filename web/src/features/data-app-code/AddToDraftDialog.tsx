import { Button } from '@keboola/design'
import { useState } from 'react'
import { humanError } from '../../api/errorMessages'
import { DialogShell, formatBytes, pluralize } from '../../patterns'
import {
  ENV_NOTE,
  SKIP_TEXT,
  describeCommitError,
  type PlannedRow,
  type SkippedItem,
  type UploadItem,
} from './uploads'
import type { CodeSession } from './useCodeSession'

export type PlannedUpload = { rows: (UploadItem & PlannedRow)[]; skipped: SkippedItem[] }

export function AddToDraftDialog({
  plan,
  session,
  onClose,
}: {
  plan: PlannedUpload
  session: CodeSession
  onClose: () => void
}) {
  const [tried, setTried] = useState(false)
  const count = plan.rows.length
  const hasEnv = plan.skipped.some((item) => item.reason === 'env')
  const add = async () => {
    setTried(true)
    const parts: Record<string, Blob> = {}
    const ops = plan.rows.map((row, index) => {
      const part = `p${index}`
      parts[part] = row.file
      return { op: 'put' as const, path: row.path, part }
    })
    if (await session.apply(ops, parts)) onClose()
  }
  return (
    <DialogShell
      open
      size="large"
      title="Add to the draft"
      onDismiss={onClose}
      error={
        tried && session.saveError ? describeCommitError(session.saveError, humanError) : undefined
      }
      actions={
        <>
          <Button variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          <Button
            variant="primary"
            isLoading={session.saving}
            disabled={count === 0 || session.saving}
            disabledReason={count === 0 ? 'Nothing here can be added.' : undefined}
            onClick={() => void add()}
          >
            {`Add ${pluralize(count, 'file')}`}
          </Button>
        </>
      }
    >
      {count > 0 ? (
        <ul className="tw:m-0 tw:flex tw:max-h-64 tw:list-none tw:flex-col tw:gap-1 tw:overflow-auto tw:p-0 tw:text-sm">
          {plan.rows.map((row) => (
            <li key={row.path} className="tw:flex tw:justify-between tw:gap-3">
              <span className="tw:min-w-0 tw:break-all">{row.path}</span>
              <span className="tw:shrink-0 tw:text-muted-foreground">
                {row.kind === 'replaces' ? 'Replaces · ' : ''}
                {formatBytes(row.size)}
              </span>
            </li>
          ))}
        </ul>
      ) : null}
      {plan.skipped.length > 0 ? (
        <div className="tw:flex tw:flex-col tw:gap-1 tw:text-sm">
          <p className="tw:m-0 tw:font-medium">Skipped</p>
          <ul className="tw:m-0 tw:flex tw:max-h-40 tw:list-none tw:flex-col tw:gap-1 tw:overflow-auto tw:p-0">
            {plan.skipped.map((item) => (
              <li key={item.path} className="tw:flex tw:justify-between tw:gap-3">
                <span className="tw:min-w-0 tw:break-all">{item.path}</span>
                <span className="tw:shrink-0 tw:text-muted-foreground">
                  {SKIP_TEXT[item.reason]}
                </span>
              </li>
            ))}
          </ul>
          {hasEnv ? <p className="tw:m-0 tw:text-muted-foreground">{ENV_NOTE}</p> : null}
        </div>
      ) : null}
    </DialogShell>
  )
}
