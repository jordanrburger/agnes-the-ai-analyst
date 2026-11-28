import { Badge } from '@keboola/design'
import { useEffect } from 'react'
import { OrgChartDots, type OrgChartKey } from '../../patterns/OrgChart'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralWord } from '../../patterns/pluralize'
import { OwnGroupsFailed, membersText } from './GroupsControls'
import { groupDots } from './orgChartNodes'
import { ownGroupsFailed, type GroupsLayer, type LayerGroup } from './useGroupsLayer'

const bySlot = (a: LayerGroup, b: LayerGroup) => (a.slot ?? 0) - (b.slot ?? 0)

export function groupsExportKey(layer: GroupsLayer): OrgChartKey | undefined {
  const rows = layer.groups
    .filter((group) => group.on && group.label !== undefined)
    .sort(bySlot)
    .flatMap((group) =>
      group.colour
        ? [
            {
              label: group.label ?? '',
              main: group.colour.main,
              mainDark: group.colour.mainDark,
              detail: membersText(group),
            },
          ]
        : [],
    )
  return rows.length > 0 ? { title: 'Groups', rows } : undefined
}

function emptyText(layer: GroupsLayer): string {
  return layer.own
    ? 'You are in no groups yet. Add one in Display to colour its members.'
    : 'No group is coloured. Turn one on or add one in Display.'
}

export function GroupsKey({
  layer,
  hovered,
  onHover,
}: {
  layer: GroupsLayer
  hovered?: string
  onHover?: (id: string | undefined) => void
}) {
  useEffect(() => () => onHover?.(undefined), [onHover])
  if (layer.deciding) return null
  const lit = layer.groups.filter((group) => group.on && group.label !== undefined).sort(bySlot)
  if (ownGroupsFailed(layer))
    return (
      <div className="tw:basis-full">
        <OwnGroupsFailed layer={layer} />
      </div>
    )
  if (layer.coloured.length === 0)
    return (
      <p className="tw:m-0 tw:basis-full tw:text-sm tw:text-muted-foreground">{emptyText(layer)}</p>
    )
  const light = (group: LayerGroup | undefined) =>
    onHover?.(group && !group.loading && !group.failed ? group.id : undefined)
  return (
    <ul
      aria-label="Coloured groups"
      className="tw:m-0 tw:flex tw:basis-full tw:list-none tw:flex-wrap tw:items-center tw:gap-2 tw:p-0"
    >
      {lit.map((group) => {
        const members = membersText(group)
        return (
          <li key={group.id}>
            <Badge.Root
              variant="pill"
              color="gray-inverse"
              tabIndex={onHover ? 0 : undefined}
              title={members ? `${group.label ?? ''} · ${members}` : group.label}
              data-hovered={hovered === group.id || undefined}
              onMouseEnter={() => light(group)}
              onMouseLeave={() => light(undefined)}
              onFocus={() => light(group)}
              onBlur={() => light(undefined)}
            >
              <Badge.Addon align="inline-start">
                <OrgChartDots dots={groupDots([group])} />
              </Badge.Addon>
              <Badge.Label>{group.label}</Badge.Label>
              {group.memberCount !== undefined && (
                <Badge.Addon align="inline-end">
                  {formatNumber(group.memberCount)}
                  <span className="tw:sr-only">{` ${pluralWord(group.memberCount, 'member', 'members')}`}</span>
                </Badge.Addon>
              )}
            </Badge.Root>
          </li>
        )
      })}
    </ul>
  )
}
