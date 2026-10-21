import { Badge } from '@keboola/design'
import { InfoTip } from '../../patterns'
import { domainLabel, isUnknownDomain } from './format'
import type { Domain } from './types'

export function DomainCell({
  domainIds,
  unsharedIds,
  domains,
  emptyText = 'None',
}: {
  domainIds: readonly string[]
  unsharedIds: readonly string[]
  domains: readonly Domain[]
  emptyText?: string
}) {
  if (domainIds.length === 0) return <span>{emptyText}</span>
  return (
    <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-1">
      {domainIds.map((id) =>
        isUnknownDomain(domains, id) ? (
          <span key={id} className="tw:inline-flex tw:items-center tw:gap-1">
            <Badge variant="pill" color="gray-inverse">
              Unknown domain
            </Badge>
            <InfoTip label="Domain id">{id}</InfoTip>
          </span>
        ) : unsharedIds.includes(id) ? (
          <span key={id} className="tw:inline-flex tw:flex-wrap tw:items-center tw:gap-1">
            <Badge variant="pill" color="orange-inverse">
              {domainLabel(domains, id)}
            </Badge>
            <span className="tw:text-xs">Not shared</span>
          </span>
        ) : (
          <Badge key={id} variant="pill" color="gray-inverse">
            {domainLabel(domains, id)}
          </Badge>
        ),
      )}
    </span>
  )
}
