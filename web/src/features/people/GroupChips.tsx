import { Badge } from '@keboola/design'
import { Fragment } from 'react'
import { ResourceChip, ResourceGroup } from '../../patterns'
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
    <ResourceGroup label="Groups">
      {shown.map((group) => (
        <Fragment key={group.id}>
          <ResourceChip
            kind="group"
            name={group.label}
            href={groupHref(group.id)}
            title={`${group.label} · ${GROUP_ORIGIN_LABELS[group.origin]}`}
            size={size}
          />
          {group.unlisted && <Badge color="gray-inverse">Unlisted</Badge>}
        </Fragment>
      ))}
      {hidden > 0 && <ResourceChip.More count={hidden} href={moreHref} size={size} />}
    </ResourceGroup>
  )
}
