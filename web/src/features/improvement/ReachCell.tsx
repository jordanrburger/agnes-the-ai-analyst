import { AppLink } from '../../patterns'
import type { SharedWith } from './format'
import { useCanOpenAccess } from './access'
import { accessPath } from './format'
import { describeReach } from './reach'
import type { Domain } from './types'

export function ReachCell({
  shared,
  domains,
  retired = false,
  showReason = true,
}: {
  shared: SharedWith
  domains: readonly Domain[]
  retired?: boolean
  showReason?: boolean
}) {
  const reach = describeReach(shared, domains, retired, useCanOpenAccess())
  return (
    <span className="tw:flex tw:flex-col tw:gap-1">
      <span className="tw:break-words">{reach.text}</span>
      {showReason && reach.reason && (
        <span className="tw:text-xs tw:opacity-70">{reach.reason}</span>
      )}
      {showReason && reach.fixDomainId && (
        <span className="tw:text-xs">
          <AppLink href={accessPath(reach.fixDomainId)}>Open Access</AppLink>
        </span>
      )}
    </span>
  )
}
