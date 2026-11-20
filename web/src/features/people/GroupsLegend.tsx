import { Button, Card, Switch } from '@keboola/design'
import { useState, type ReactNode } from 'react'
import { CollapsibleList, SkeletonBlock, StateView } from '../../patterns'
import { OrgChartDots } from '../../patterns/OrgChart'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import { GroupAddPicker } from './GroupAddPicker'
import { groupDots } from './orgChartNodes'
import { MAX_COLOURED_GROUPS } from './peopleView'
import type { GroupsLayer, LayerGroup } from './useGroupsLayer'

const OVERLAPS_SHOWN = 3

export const GROUPS_FULL = `At most ${MAX_COLOURED_GROUPS} groups are coloured at once. Turn one off to colour another.`

const capitalised = (text: string): string => text.charAt(0).toUpperCase() + text.slice(1)

function membersText(group: LayerGroup): string | undefined {
  if (group.memberCount === undefined) return undefined
  if (group.truncated && group.listed !== undefined)
    return `first ${formatNumber(group.loadedCount)} of ${pluralize(group.listed, 'member', 'members')}`
  return pluralize(group.memberCount, 'member', 'members')
}

function description(group: LayerGroup): ReactNode {
  if (group.failed)
    return (
      <span className="tw:flex tw:items-center tw:gap-2">
        <span>Members could not be loaded</span>
        <Button variant="inline" onClick={group.retry}>
          Try again
        </Button>
      </span>
    )
  if (group.loading)
    return <SkeletonBlock label={`Loading the members of ${group.label ?? 'a group'}`} lines={1} />
  const words = [group.colour ? capitalised(group.colour.name) : null, membersText(group)]
    .filter(Boolean)
    .join(' · ')
  if (!group.colour) return words || undefined
  return (
    <span className="tw:flex tw:items-center tw:gap-2">
      <OrgChartDots dots={groupDots([group])} />
      <span>{words}</span>
    </span>
  )
}

function emptyText(layer: GroupsLayer): string {
  return layer.own
    ? 'You are in no groups yet. Add a group to colour its members.'
    : 'No group is coloured yet. Add a group to colour its members.'
}

export function GroupsLegend({
  layer,
  label,
  hovered,
  onHover,
}: {
  layer: GroupsLayer
  label: string
  hovered?: string
  onHover?: (id: string | undefined) => void
}) {
  const [picking, setPicking] = useState(false)
  const lit = layer.groups.filter((group) => group.on)
  const hover = (group: LayerGroup | undefined) =>
    onHover?.(group && group.on && !group.loading && !group.failed ? group.id : undefined)
  return (
    <aside aria-label={label}>
      <Card bordered padding="small">
        <div className="tw:flex tw:flex-col tw:gap-3">
          <h3 className="tw:m-0 tw:text-sm tw:font-semibold">Groups</h3>
          {layer.deciding ? (
            <StateView state="loading" message="Loading your groups" />
          ) : layer.groups.length === 0 ? (
            <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{emptyText(layer)}</p>
          ) : (
            <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-2 tw:p-0">
              {layer.groups.map((group) => (
                <li
                  key={group.id}
                  data-hovered={hovered === group.id || undefined}
                  onMouseEnter={() => hover(group)}
                  onMouseLeave={() => hover(undefined)}
                  onFocus={() => hover(group)}
                  onBlur={() => hover(undefined)}
                >
                  {group.label === undefined ? (
                    <SkeletonBlock label="Loading a group" lines={1} />
                  ) : (
                    <Switch
                      checked={group.on}
                      disabled={!group.on && layer.full}
                      onCheckedChange={(on: boolean) => layer.toggle(group.id, on)}
                      description={description(group)}
                    >
                      {group.label}
                    </Switch>
                  )}
                </li>
              ))}
            </ul>
          )}
          {layer.full && (
            <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">{GROUPS_FULL}</p>
          )}
          <Button
            variant="secondary"
            size="small"
            disabledReason={layer.full ? GROUPS_FULL : undefined}
            onClick={() => setPicking(true)}
          >
            Add a group…
          </Button>
          {lit.length > 1 && (
            <section aria-label="Overlaps" className="tw:flex tw:flex-col tw:gap-1">
              <h3 className="tw:m-0 tw:text-xs tw:font-semibold tw:text-muted-foreground">
                Overlaps
              </h3>
              {layer.overlaps.length === 0 ? (
                <p className="tw:m-0 tw:text-sm">The coloured groups share nobody.</p>
              ) : (
                <CollapsibleList
                  label="Overlaps"
                  initialCount={OVERLAPS_SHOWN}
                  items={layer.overlaps.map((overlap) => {
                    const text = `${overlap.first} ∩ ${overlap.second} · ${formatNumber(overlap.count)}`
                    return {
                      id: overlap.key,
                      summary: (
                        <span className="tw:text-xs" title={text}>
                          {text}
                        </span>
                      ),
                    }
                  })}
                />
              )}
            </section>
          )}
        </div>
      </Card>
      <GroupAddPicker
        open={picking}
        taken={layer.groups.map((group) => group.id)}
        onPick={layer.add}
        onDismiss={() => setPicking(false)}
      />
    </aside>
  )
}
