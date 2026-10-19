import { Badge } from '@keboola/design'
import { InfoTip } from '../../patterns'
import { domainName } from './format'
import { isUnknownDomain } from './reach'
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
        ) : (
          <Badge
            key={id}
            variant="pill"
            color={unsharedIds.includes(id) ? 'orange-inverse' : 'gray-inverse'}
          >
            {domainName(domains, id)}
          </Badge>
        ),
      )}
    </span>
  )
}
