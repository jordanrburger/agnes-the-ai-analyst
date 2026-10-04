import { Button, Textarea } from '@keboola/design'
import { useEffect, useId, useState } from 'react'
import { ExposureFacts } from './ExposureFacts'
import type { ExposureView } from './types'

export type ContainmentControl =
  | 'freeze_wallet'
  | 'unfreeze_wallet'
  | 'freeze_person'
  | 'revoke_mandate'
  | 'block_merchant'
  | 'revoke_access'

export const REASON_MAX = 500

const SIGNED_CONTINUE = 'Signed payments can still settle'

interface ControlCopy {
  title: string
  confirm: string
  tone: 'danger' | 'primary'
  stops: (scope: string) => string
  continues: string[]
}

export const CONTAINMENT_COPY: Record<ContainmentControl, ControlCopy> = {
  freeze_wallet: {
    title: 'Freeze the Agent Wallet',
    confirm: 'Freeze wallet',
    tone: 'danger',
    stops: () => 'Every new purchase by every agent is refused.',
    continues: [SIGNED_CONTINUE, 'Purchased access already paid for keeps working'],
  },
  unfreeze_wallet: {
    title: 'Unfreeze the Agent Wallet',
    confirm: 'Unfreeze wallet',
    tone: 'primary',
    stops: () => 'Nothing stops. Agents can buy again within their limits.',
    continues: [SIGNED_CONTINUE],
  },
  freeze_person: {
    title: 'Freeze a Spending Allowance',
    confirm: 'Freeze allowance',
    tone: 'danger',
    stops: (scope) => `New purchases funded by ${scope} are refused.`,
    continues: [SIGNED_CONTINUE],
  },
  revoke_mandate: {
    title: 'Revoke a Spending Mandate',
    confirm: 'Revoke mandate',
    tone: 'danger',
    stops: (scope) => `No new purchase can be made under ${scope}.`,
    continues: [SIGNED_CONTINUE],
  },
  block_merchant: {
    title: 'Block a Merchant',
    confirm: 'Block merchant',
    tone: 'danger',
    stops: (scope) => `New purchases from ${scope} are refused.`,
    continues: [SIGNED_CONTINUE],
  },
  revoke_access: {
    title: 'Revoke purchased access',
    confirm: 'Revoke access',
    tone: 'danger',
    stops: (scope) => `${scope} can no longer use this purchased access.`,
    continues: [SIGNED_CONTINUE],
  },
}

export function reasonIsValid(reason: string): boolean {
  const length = reason.trim().length
  return length > 0 && length <= REASON_MAX
}

export interface ContainmentDialogProps {
  open: boolean
  control: ContainmentControl
  scopeLabel: string
  exposure: ExposureView | null | undefined
  exposureError?: string | null
  reasonRequired: boolean
  busy: boolean
  error?: string | null
  onCancel: () => void
  onConfirm: (reason: string) => void
}

export function ContainmentDialog({
  open,
  control,
  scopeLabel,
  exposure,
  exposureError,
  reasonRequired,
  busy,
  error,
  onCancel,
  onConfirm,
}: ContainmentDialogProps) {
  const titleId = useId()
  const reasonId = useId()
  const [reason, setReason] = useState('')
  const copy = CONTAINMENT_COPY[control]
  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onCancel()
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [open, onCancel])
  const tooLong = reason.trim().length > REASON_MAX
  const canConfirm = !busy && !tooLong && (!reasonRequired || reasonIsValid(reason))
  return (
    <div
      className={'modal-backdrop' + (open ? ' is-open' : '')}
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
      hidden={!open}
      onClick={(e) => e.target === e.currentTarget && onCancel()}
    >
      <div className="modal-card tw:flex tw:flex-col tw:gap-3">
        <h3 id={titleId}>{copy.title}</h3>
        <p className="sub">{scopeLabel}</p>
        <section aria-label="What stops" className="tw:flex tw:flex-col tw:gap-1">
          <strong>What stops</strong>
          <span>{copy.stops(scopeLabel)}</span>
        </section>
        <section aria-label="What keeps running" className="tw:flex tw:flex-col tw:gap-1">
          <strong>What keeps running</strong>
          <ul className="tw:m-0 tw:pl-5">
            {copy.continues.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </section>
        <ExposureFacts title="Remaining Exposure now" exposure={exposure} error={exposureError} />
        <div className="tw:flex tw:flex-col tw:gap-1">
          <label htmlFor={reasonId}>
            {reasonRequired ? 'Reason (required)' : 'Reason (optional)'}
          </label>
          <Textarea
            id={reasonId}
            value={reason}
            onValueChange={setReason}
            minRows={2}
            state={tooLong ? 'error' : 'default'}
            aria-invalid={tooLong}
            aria-required={reasonRequired}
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
            variant={copy.tone === 'danger' ? 'danger' : 'primary'}
            disabled={!canConfirm}
            onClick={() => onConfirm(reason.trim())}
          >
            {copy.confirm}
          </Button>
        </div>
      </div>
    </div>
  )
}
