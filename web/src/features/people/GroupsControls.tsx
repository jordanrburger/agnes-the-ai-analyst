import { Button, ButtonInline, Collapsible, Switch } from '@keboola/design'
import { useState, type ReactNode } from 'react'
import { humanError } from '../../api/errorMessages'
import { SkeletonBlock, StateView } from '../../patterns'
import { OrgChartDots } from '../../patterns/OrgChart'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import { GroupAddPicker } from './GroupAddPicker'
import { groupDots } from './orgChartNodes'
import { MAX_COLOURED_GROUPS } from './peopleView'
import { QuickFilterRows } from './QuickFilter'
import { ownGroupsFailed, type GroupsLayer, type LayerGroup } from './useGroupsLayer'

const GROUPS_FULL = `At most ${MAX_COLOURED_GROUPS} groups are coloured at once. Turn one off to colour another.`

const GROUP_NOUN = { one: 'group', other: 'groups' }

const capitalised = (text: string): string => text.charAt(0).toUpperCase() + text.slice(1)

export function membersText(group: LayerGroup): string | undefined {
  if (group.memberCount === undefined) return undefined
  if (group.truncated && group.listed !== undefined)
    return `first ${formatNumber(group.loadedCount)} of ${pluralize(group.listed, 'member', 'members')}`
  return pluralize(group.memberCount, 'member', 'members')
}

function groupName(group: LayerGroup): string | undefined {
  if (group.label !== undefined) return group.label
  if (group.gone) return 'A group you can’t see'
  if (group.failed) return 'A group that could not be loaded'
  return undefined
}

export function OwnGroupsFailed({ layer }: { layer: GroupsLayer }) {
  return (
    <StateView
      state="failed"
      message={`Your groups could not be loaded. ${humanError(layer.error)}`}
      action={
        <Button variant="secondary" onClick={layer.retry}>
          Try again
        </Button>
      }
    />
  )
}

function description(group: LayerGroup): ReactNode {
  if (group.gone)
    return group.on
      ? 'It is not shown in People any more. Turn it off to stop colouring it.'
      : 'It is not shown in People any more.'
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

function groupsEmptyText(layer: GroupsLayer): string {
  return layer.own
    ? 'You are in no groups yet. Add a group to colour its members.'
    : 'No group is coloured yet. Add a group to colour its members.'
}

function foldedSummary(layer: GroupsLayer): string {
  const lit = layer.groups.filter((group) => group.on).length
  if (layer.deciding) return 'Loading your groups'
  if (ownGroupsFailed(layer)) return 'Your groups could not be loaded'
  if (lit === 0) return 'No group coloured'
  return `${pluralize(lit, 'group', 'groups')} coloured`
}

function GroupSwitches({ layer }: { layer: GroupsLayer }) {
  return (
    <QuickFilterRows
      rows={layer.groups}
      noun={GROUP_NOUN}
      searchText={(group) => groupName(group) ?? ''}
      nothingFound="No group matches."
    >
      {(visible) => (
        <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-2 tw:p-0">
          {visible.map((group) => {
            const name = groupName(group)
            return (
              <li key={group.id}>
                {name === undefined ? (
                  <SkeletonBlock label="Loading a group" lines={1} />
                ) : (
                  <Switch
                    checked={group.on}
                    disabled={!group.on && layer.full}
                    onCheckedChange={(on: boolean) => layer.toggle(group.id, on)}
                    description={description(group)}
                  >
                    {name}
                  </Switch>
                )}
              </li>
            )
          })}
        </ul>
      )}
    </QuickFilterRows>
  )
}

export function GroupsControls({ layer }: { layer: GroupsLayer }) {
  const [picking, setPicking] = useState(false)
  const [open, setOpen] = useState(false)
  const lit = layer.groups.filter((group) => group.on && group.colour)
  const ownFailed = ownGroupsFailed(layer)
  return (
    <Collapsible open={open} onOpenChange={setOpen}>
      <div className="tw:flex tw:items-center tw:gap-2 tw:pl-3">
        {lit.length > 0 && <OrgChartDots dots={groupDots(lit)} />}
        <span className="tw:text-sm tw:text-muted-foreground">{foldedSummary(layer)}</span>
        <Collapsible.Trigger asChild>
          <ButtonInline>{open ? 'Hide groups' : 'Choose groups'}</ButtonInline>
        </Collapsible.Trigger>
      </div>
      <Collapsible.Content>
        <div
          role="group"
          aria-label="Groups to colour"
          className="tw:mt-2 tw:flex tw:flex-col tw:gap-3 tw:border-l-2 tw:border-border tw:pl-3"
        >
          {layer.deciding ? (
            <StateView state="loading" message="Loading your groups" />
          ) : (
            <>
              {ownFailed && <OwnGroupsFailed layer={layer} />}
              {layer.groups.length > 0 ? (
                <GroupSwitches layer={layer} />
              ) : (
                !ownFailed && (
                  <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
                    {groupsEmptyText(layer)}
                  </p>
                )
              )}
            </>
          )}
          {layer.full && (
            <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">{GROUPS_FULL}</p>
          )}
          <span>
            <Button
              variant="secondary"
              size="small"
              disabledReason={layer.full ? GROUPS_FULL : undefined}
              onClick={() => setPicking(true)}
            >
              Add a group…
            </Button>
          </span>
          <GroupAddPicker
            open={picking}
            taken={layer.groups.map((group) => group.id)}
            onPick={layer.add}
            onDismiss={() => setPicking(false)}
          />
        </div>
      </Collapsible.Content>
    </Collapsible>
  )
}
