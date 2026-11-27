import { InfoTip, StatusMark } from '../../patterns'
import { useCanOpenAccess } from './access'
import { cosignText } from './cosign'
import { reviewStatus } from './review-status'
import type { Domain, ProposalSummary } from './types'

export interface StatusCellProps {
  proposal: ProposalSummary
  domains: readonly Domain[]
}

export const StatusCell = ({ proposal, domains }: StatusCellProps) => {
  const status = reviewStatus(proposal, domains, useCanOpenAccess())
  if (!status) return null
  const cosigned = cosignText(proposal, domains)
  const detail = [status.detail, cosigned && `${cosigned}.`].filter(Boolean).join(' ')
  return (
    <span className="tw:inline-flex tw:flex-col tw:gap-1">
      <span className="tw:inline-flex tw:items-center tw:gap-2">
        <StatusMark tone={status.tone} label={status.label} />
        {detail && <InfoTip label={`About: ${status.label}`}>{detail}</InfoTip>}
      </span>
      {status.note && <span className="tw:text-xs tw:text-muted-foreground">{status.note}</span>}
    </span>
  )
}
