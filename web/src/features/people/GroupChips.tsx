import { Badge } from '@keboola/design'
import { ResourceChip } from '../../patterns'
import { GROUP_ORIGIN_LABELS, groupHref, type PersonGroup } from './model'

export function GroupChips({
  groups,
  max,
  moreHref,
  size = 'sm',
}: {
  groups: readonly PersonGroup[]
  max?: number
  moreHref?: string
  size?: 'sm' | 'md'
}) {
  const shown = max === undefined ? groups : groups.slice(0, max)
  const hidden = groups.length - shown.length
  return (
    <span
      className="tw:inline-flex tw:flex-wrap tw:items-center tw:gap-1.5"
      role="list"
      aria-label="Groups"
    >
      {shown.map((group) => (
        <span key={group.id} role="listitem" className="tw:inline-flex tw:items-center tw:gap-1">
          <ResourceChip
            kind="group"
            name={group.label}
            href={groupHref(group.id)}
            title={`${group.label} · ${GROUP_ORIGIN_LABELS[group.origin]}`}
            size={size}
          />
          {group.unlisted && <Badge color="gray-inverse">Unlisted</Badge>}
        </span>
      ))}
      {hidden > 0 && (
        <span role="listitem">
          <ResourceChip.More count={hidden} href={moreHref} size={size} />
        </span>
      )}
    </span>
  )
}
