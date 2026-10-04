import { Button, Textarea } from '@keboola/design'
import { useEffect, useId, useState } from 'react'
import { ExposureFacts, REASON_MAX, type ExposureView } from '../ui'

export type ResetKind = 'unblock' | 'standard'

const COPY: Record<ResetKind, { title: string; confirm: string; effect: string }> = {
  unblock: {
    title: 'Unblock',
    confirm: 'Unblock',
    effect:
      'Agents can pay this merchant again, within the usual limits. The merchant gets standard limits.',
  },
  standard: {
    title: 'Back to standard limits:',
    confirm: 'Back to standard limits',
    effect:
      'The merchant loses its own daily and monthly ceiling. Agents can still pay it within the usual limits.',
  },
}

export interface ResetDialogProps {
  kind: ResetKind
  name: string
  exposure: ExposureView | null | undefined
  exposureError: string | null
  busy: boolean
  error: string | null
  onCancel: () => void
  onConfirm: (reason: string) => void
}

export function ResetDialog({
  kind,
  name,
  exposure,
  exposureError,
  busy,
  error,
  onCancel,
  onConfirm,
}: ResetDialogProps) {
  const titleId = useId()
  const reasonId = useId()
  const [reason, setReason] = useState('')
  const copy = COPY[kind]
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onCancel()
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [onCancel])
  const tooLong = reason.trim().length > REASON_MAX
  return (
    <div
      className="modal-backdrop is-open"
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
      onClick={(e) => e.target === e.currentTarget && onCancel()}
    >
      <div className="modal-card tw:flex tw:flex-col tw:gap-3">
        <h3 id={titleId}>{`${copy.title} ${name}`}</h3>
        <p>{copy.effect}</p>
        <ExposureFacts title="Remaining Exposure now" exposure={exposure} error={exposureError} />
        <div className="tw:flex tw:flex-col tw:gap-1">
          <label htmlFor={reasonId}>Reason (optional)</label>
          <Textarea
            id={reasonId}
            value={reason}
            onValueChange={setReason}
            minRows={2}
            state={tooLong ? 'error' : 'default'}
            aria-invalid={tooLong}
          />
          {tooLong && (
            <span role="alert">{`The reason is longer than ${REASON_MAX} characters.`}</span>
          )}
        </div>
        {error && <p role="alert">{error}</p>}
        <div className="modal-actions">
          <Button type="button" variant="outline" onClick={onCancel}>
            Cancel
          </Button>
          <Button
            type="button"
            variant="primary"
            disabled={busy || tooLong}
            onClick={() => onConfirm(reason.trim())}
          >
            {copy.confirm}
          </Button>
        </div>
      </div>
    </div>
  )
}
