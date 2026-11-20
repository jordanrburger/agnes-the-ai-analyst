import { Button, Card, Switch } from '@keboola/design'
import { useState, type CSSProperties } from 'react'
import { StateView } from '../../patterns'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import { GroupAddPicker } from './GroupAddPicker'
import { MAX_COLOURED_GROUPS } from './peopleView'
import type { GroupsLayer, LayerGroup } from './useGroupsLayer'

const capitalised = (text: string): string => text.charAt(0).toUpperCase() + text.slice(1)

function Swatch({ group }: { group: LayerGroup }) {
  if (!group.colour) return null
  return (
    <span
      className="org-chart__dot"
      aria-hidden
      style={
        {
          '--oc-main': group.colour.main,
          '--oc-main-dark': group.colour.mainDark,
        } as CSSProperties
      }
    />
  )
}

function members(group: LayerGroup): string {
  if (group.failed) return 'Members could not be loaded'
  if (group.memberCount === undefined) return 'Loading members'
  return pluralize(group.memberCount, 'member', 'members')
}

export function GroupsLegend({
  layer,
  hovered,
  onHover,
}: {
  layer: GroupsLayer
  hovered: string | undefined
  onHover: (id: string | undefined) => void
}) {
  const [picking, setPicking] = useState(false)
  const lit = layer.groups.filter((group) => group.colour)
  return (
    <aside className="tw:w-72 tw:max-w-full tw:shrink-0" aria-label="Groups on the chart">
      <Card className="tw:flex tw:flex-col tw:gap-3 tw:p-4">
        <h3 className="tw:m-0 tw:text-sm tw:font-semibold">Groups</h3>
        {layer.groups.length === 0 ? (
          layer.loading ? (
            <StateView state="loading" message="Loading groups" />
          ) : (
            <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
              You are in no groups yet. Add a group to colour its members.
            </p>
          )
        ) : (
          <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-2 tw:p-0">
            {layer.groups.map((group) => (
              <li
                key={group.id}
                data-hovered={hovered === group.id || undefined}
                onMouseEnter={() => onHover(group.colour ? group.id : undefined)}
                onMouseLeave={() => onHover(undefined)}
                onFocus={() => onHover(group.colour ? group.id : undefined)}
                onBlur={() => onHover(undefined)}
              >
                <Switch
                  checked={Boolean(group.colour)}
                  disabled={!group.colour && layer.full}
                  onCheckedChange={(on: boolean) => layer.toggle(group.id, on)}
                  description={
                    <span className="tw:flex tw:items-center tw:gap-2">
                      {group.colour && <Swatch group={group} />}
                      <span>
                        {[group.colour ? capitalised(group.colour.name) : null, members(group)]
                          .filter(Boolean)
                          .join(' · ')}
                      </span>
                      {group.failed && (
                        <Button variant="inline" onClick={group.retry}>
                          Try again
                        </Button>
                      )}
                    </span>
                  }
                >
                  {group.label}
                </Switch>
              </li>
            ))}
          </ul>
        )}
        {layer.full && (
          <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
            {`At most ${MAX_COLOURED_GROUPS} groups are coloured at once. Turn one off to colour another.`}
          </p>
        )}
        <Button variant="secondary" size="small" onClick={() => setPicking(true)}>
          Add a group…
        </Button>
        {lit.length > 1 && (
          <section aria-label="Overlaps" className="tw:flex tw:flex-col tw:gap-1">
            <h4 className="tw:m-0 tw:text-xs tw:font-semibold tw:text-muted-foreground">
              Overlaps
            </h4>
            {layer.overlaps.length === 0 ? (
              <p className="tw:m-0 tw:text-sm">The coloured groups share nobody.</p>
            ) : (
              <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0 tw:text-sm">
                {layer.overlaps.map((overlap) => (
                  <li key={overlap.key}>
                    {`${overlap.first} ∩ ${overlap.second} · ${formatNumber(overlap.count)}`}
                  </li>
                ))}
              </ul>
            )}
          </section>
        )}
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
