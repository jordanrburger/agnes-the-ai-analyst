import { useState } from 'react'
import { ConfirmAction } from '../../../patterns'
import { ExposureFacts } from './ExposureFacts'
import { ReasonField, reasonIsValid, reasonTooLong, StopsAndContinues } from './ReasonField'
import type { ExposureView } from './types'

export type ContainmentControl =
  | 'freeze_wallet'
  | 'unfreeze_wallet'
  | 'resume_reconciliation'
  | 'freeze_person'
  | 'revoke_mandate'
  | 'block_merchant'
  | 'revoke_access'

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
  resume_reconciliation: {
    title: 'Resume wallet reconciliation',
    confirm: 'Resume reconciliation',
    tone: 'primary',
    stops: () =>
      'Nothing stops. Purchases are accepted again; the next run checks the chain and halts again if it still disagrees.',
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
    continues: [
      SIGNED_CONTINUE,
      'A payment the merchant already received can still be collected until its window ends',
      'The agent keeps its other mandates',
    ],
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
  const [reason, setReason] = useState('')
  const copy = CONTAINMENT_COPY[control]
  if (!open) return null
  const allowed = !reasonTooLong(reason) && (!reasonRequired || reasonIsValid(reason))
  return (
    <ConfirmAction
      open
      title={copy.title}
      body={scopeLabel}
      confirmLabel={copy.confirm}
      busy={busy}
      confirmDisabled={!allowed}
      tone={copy.tone}
      onCancel={onCancel}
      onConfirm={() => onConfirm(reason.trim())}
    >
      <StopsAndContinues stops={copy.stops(scopeLabel)} continues={copy.continues} />
      <ExposureFacts title="Remaining Exposure now" exposure={exposure} error={exposureError} />
      <ReasonField value={reason} required={reasonRequired} onChange={setReason} />
      {error && <p role="alert">{error}</p>}
    </ConfirmAction>
  )
}
