import { AppLink, InfoTip, StatusMark } from '../../patterns'
import { useCanOpenAccess } from './access'
import { reviewStatus } from './review-status'
import type { Domain, ProposalSummary } from './types'

export interface StatusCellProps {
  proposal: ProposalSummary
  domains: readonly Domain[]
}

export const StatusCell = ({ proposal, domains }: StatusCellProps) => {
  const status = reviewStatus(proposal, domains, useCanOpenAccess())
  if (!status) return null
  return (
    <span className="tw:inline-flex tw:max-w-52 tw:flex-col tw:gap-1">
      <span className="tw:inline-flex tw:items-center tw:gap-2">
        {status.href ? (
          <AppLink href={status.href}>{status.label}</AppLink>
        ) : (
          <StatusMark tone={status.tone} label={status.label} />
        )}
        {status.detail && <InfoTip label={`About: ${status.label}`}>{status.detail}</InfoTip>}
      </span>
      <span className="tw:text-xs tw:text-muted-foreground">{status.note}</span>
    </span>
  )
}
