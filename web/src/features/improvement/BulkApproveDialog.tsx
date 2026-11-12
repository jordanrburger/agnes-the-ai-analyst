import { ConfirmAction } from '../../patterns'
import { changeSummary, warningSummary } from './bulk'
import { retiresAcross } from './effects'
import type { RejectProgress } from './RejectDialog'
import type { ProposalSummary } from './types'
import { pluralize } from '../../patterns/pluralize'

export interface BulkApproveDialogProps {
  open: boolean
  proposals: readonly ProposalSummary[]
  busy: boolean
  progress: RejectProgress | null
  onCancel: () => void
  onConfirm: () => void
}

export function BulkApproveDialog({
  open,
  proposals,
  busy,
  progress,
  onCancel,
  onConfirm,
}: BulkApproveDialogProps) {
  const total = proposals.length
  const warnings = warningSummary(proposals)
  const retires = retiresAcross(proposals)
  return (
    <ConfirmAction
      open={open}
      title={`Approve ${pluralize(total, 'proposal')}?`}
      body={
        <div className="tw:flex tw:flex-col tw:gap-2">
          <p>{changeSummary(proposals)}</p>
          {retires && <p>{`Retires: ${retires}.`}</p>}
          {warnings && <p>{`Check first: ${warnings}`}</p>}
        </div>
      }
      confirmLabel={warnings ? `Approve ${total} anyway` : `Approve ${total}`}
      busyLabel={
        progress
          ? `Approving ${Math.min(progress.done + 1, progress.total)} of ${progress.total}…`
          : 'Approving…'
      }
      busy={busy}
      tone="primary"
      onCancel={onCancel}
      onConfirm={onConfirm}
    />
  )
}
