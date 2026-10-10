import { useState } from 'react'
import { ConfirmAction } from '../../../patterns'
import { ExposureFacts, ReasonField, reasonTooLong, type ExposureView } from '../ui'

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
  const [reason, setReason] = useState('')
  const copy = COPY[kind]
  return (
    <ConfirmAction
      open
      title={`${copy.title} ${name}`}
      body={copy.effect}
      confirmLabel={copy.confirm}
      busy={busy}
      confirmDisabled={reasonTooLong(reason)}
      tone="primary"
      onCancel={onCancel}
      onConfirm={() => onConfirm(reason.trim())}
    >
      <ExposureFacts title="Remaining Exposure now" exposure={exposure} error={exposureError} />
      <ReasonField value={reason} required={false} onChange={setReason} />
      {error && <p role="alert">{error}</p>}
    </ConfirmAction>
  )
}
