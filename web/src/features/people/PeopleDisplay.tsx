import { Combobox, RadioGroup, Switch } from '@keboola/design'
import { Fragment, useMemo, useState } from 'react'
import { DisplayMenu } from '../../patterns/DisplayMenu'
import { matchesAllTerms } from '../../patterns/quickFilter'
import { DEFAULT_LEVELS, MAX_LEVELS, MIN_LEVELS } from './chartLevels'
import { GroupsControls } from './GroupsControls'
import { flattenUnits, unitParam, type UnitNode } from './model'
import {
  HIGHLIGHT_LABELS,
  chartScope,
  effectiveHighlights,
  forcesAgents,
  includeAgents,
  isLit,
  type MineUnit,
  type PeopleTabId,
} from './peopleScope'
import {
  DEFAULT_PEOPLE_WHO,
  NOT_IN_DIRECTORY,
  NOT_IN_DIRECTORY_PARAM,
  PEOPLE_HIGHLIGHTS,
  agentsShown,
  toggleHighlight,
  type PeopleHighlight,
  type PeopleSearch,
} from './peopleView'
import type { GroupsLayer } from './useGroupsLayer'

interface HighlightOption {
  label: string
  help: string
  adminOnly?: boolean
}

const HIGHLIGHT_OPTIONS: Record<PeopleHighlight, HighlightOption> = {
  leads: { label: HIGHLIGHT_LABELS.leads, help: 'Everyone someone reports to.' },
  agents: {
    label: HIGHLIGHT_LABELS.agents,
    help: 'The agents you can see, each under the person who answers for it.',
  },
  groups: {
    label: HIGHLIGHT_LABELS.groups,
    help: 'Colour people by the groups they belong to.',
  },
  questions: {
    label: HIGHLIGHT_LABELS.questions,
    help: 'People agents asked something in the last 7 days; a stronger tint means more.',
  },
  gaps: {
    label: HIGHLIGHT_LABELS.gaps,
    help: 'Where nobody can step in: an agent with no backup or no active owner, a person whose Responsibilities have no backup, a topic only one person holds.',
  },
  away: {
    label: HIGHLIGHT_LABELS.away,
    help: 'People who are away today, from the absences the directory imports.',
  },
  fixing: {
    label: HIGHLIGHT_LABELS.fixing,
    help: 'People whose place in the directory needs fixing: no manager, a manager the directory does not list, a loop of managers, or an account that is deactivated or no longer reported.',
    adminOnly: true,
  },
}

const AGENTS_FORCED = 'This highlight always shows agents.'

const LEVEL_CHOICES = Array.from({ length: MAX_LEVELS - MIN_LEVELS + 1 }, (_, index) => {
  const value = MIN_LEVELS + index
  return { value: String(value), label: `${value} levels` }
})

type WhoChoice = 'all' | 'mine' | 'unit' | 'outside'

interface UnitOption {
  value: string
  label: string
}

function whoLabel(search: PeopleSearch): string {
  if (search.who === 'mine') return 'My unit'
  if (search.who === 'unit')
    return search.unit === NOT_IN_DIRECTORY_PARAM ? NOT_IN_DIRECTORY : (search.unit ?? 'A unit')
  return 'Whole company'
}

const SUMMARY_NAMES_MAX = 3

export function displaySummary(search: PeopleSearch, isAdmin: boolean): string {
  const lit = effectiveHighlights(search, isAdmin)
  const named =
    lit.length === 0
      ? undefined
      : lit.length > SUMMARY_NAMES_MAX
        ? `${lit.length} lit`
        : lit.map((hl) => HIGHLIGHT_OPTIONS[hl].label).join(', ')
  return [whoLabel(search), named].filter(Boolean).join(' · ')
}

export function displayChanged(
  search: PeopleSearch,
  isAdmin: boolean,
  tab: PeopleTabId,
  levelsOffered = false,
): boolean {
  if (search.agents === false) return true
  if (tab === 'team') return false
  return (
    search.who !== DEFAULT_PEOPLE_WHO ||
    effectiveHighlights(search, isAdmin).length > 0 ||
    (levelsOffered && (search.levels ?? DEFAULT_LEVELS) !== DEFAULT_LEVELS)
  )
}

export const DISPLAY_DEFAULTS: Partial<PeopleSearch> = {
  who: DEFAULT_PEOPLE_WHO,
  unit: undefined,
  agents: undefined,
  hl: undefined,
  groups: undefined,
}

const NO_UNIT_OF_MINE: MineUnit = { path: undefined, pending: false }

export function levelsApply(
  search: PeopleSearch,
  isAdmin: boolean,
  tab: PeopleTabId,
  coloured: readonly string[],
): boolean {
  if (tab !== 'tree') return false
  const scope = chartScope(search, { isAdmin, mine: NO_UNIT_OF_MINE, coloured })
  return scope.groups.length === 0 && !scope.unit
}

function AgentsSwitch({
  checked,
  forced,
  onChange,
}: {
  checked: boolean
  forced: boolean
  onChange: (next: Partial<PeopleSearch>) => void
}) {
  return (
    <Switch
      checked={checked}
      disabled={forced}
      description={forced ? AGENTS_FORCED : undefined}
      onCheckedChange={(on: boolean) => onChange({ agents: on ? undefined : false })}
    >
      Include agents
    </Switch>
  )
}

function WhoSection({
  search,
  units,
  outsideOption,
  onChange,
}: {
  search: PeopleSearch
  units: readonly UnitNode[]
  outsideOption: boolean
  onChange: (next: Partial<PeopleSearch>) => void
}) {
  const [picking, setPicking] = useState(false)
  const outside = search.who === 'unit' && search.unit === NOT_IN_DIRECTORY_PARAM
  const chosen: WhoChoice =
    outside && outsideOption
      ? 'outside'
      : picking || search.who === 'unit'
        ? 'unit'
        : (search.who ?? 'all')
  const options = useMemo<UnitOption[]>(
    () =>
      flattenUnits(units).map((unit) => ({
        value: unitParam(unit.unit_path),
        label: unitParam(unit.unit_path),
      })),
    [units],
  )
  const current = search.who === 'unit' && !outside ? search.unit : undefined
  const selected = current
    ? (options.find((option) => option.value === current) ?? { value: current, label: current })
    : null
  const forced = forcesAgents(search)
  return (
    <>
      <RadioGroup<WhoChoice>
        aria-label="Whose cards or rows to show"
        orientation="vertical"
        value={chosen}
        onValueChange={(next) => {
          if (next === 'unit') {
            setPicking(true)
            return
          }
          setPicking(false)
          if (next === 'outside') onChange({ who: 'unit', unit: NOT_IN_DIRECTORY_PARAM })
          else onChange({ who: next === 'all' ? undefined : next, unit: undefined })
        }}
      >
        <RadioGroup.Item value="all">Whole company</RadioGroup.Item>
        <RadioGroup.Item value="mine">My unit</RadioGroup.Item>
        <RadioGroup.Item value="unit">A unit…</RadioGroup.Item>
        {outsideOption && (
          <RadioGroup.Item value="outside" description="Accounts only">
            {NOT_IN_DIRECTORY}
          </RadioGroup.Item>
        )}
      </RadioGroup>
      {chosen === 'unit' && (
        <Combobox<UnitOption>
          aria-label="Unit"
          placeholder="Find a unit"
          items={options}
          value={selected}
          allowClear={false}
          filter={(option, query) => matchesAllTerms(option.label, query)}
          itemToStringLabel={(option) => option.label}
          isItemEqualToValue={(a, b) => a.value === b.value}
          onValueChange={(next) => {
            if (!next) return
            setPicking(false)
            onChange({ who: 'unit', unit: next.value })
          }}
        />
      )}
      <AgentsSwitch checked={includeAgents(search)} forced={forced} onChange={onChange} />
    </>
  )
}

function LightUpSection({
  search,
  isAdmin,
  layer,
  onChange,
}: {
  search: PeopleSearch
  isAdmin: boolean
  layer: GroupsLayer
  onChange: (next: Partial<PeopleSearch>) => void
}) {
  return (
    <>
      {PEOPLE_HIGHLIGHTS.filter((option) => isAdmin || !HIGHLIGHT_OPTIONS[option].adminOnly).map(
        (option) => {
          const on = isLit(search, isAdmin, option)
          return (
            <Fragment key={option}>
              <Switch
                checked={on}
                description={on ? HIGHLIGHT_OPTIONS[option].help : undefined}
                onCheckedChange={() => {
                  const next = toggleHighlight(search, option)
                  onChange({ hl: next.hl, groups: next.groups })
                }}
              >
                {HIGHLIGHT_OPTIONS[option].label}
              </Switch>
              {option === 'groups' && on && <GroupsControls layer={layer} />}
            </Fragment>
          )
        },
      )}
    </>
  )
}

export function PeopleDisplay({
  tab,
  search,
  isAdmin,
  units,
  layer,
  onChange,
}: {
  tab: PeopleTabId
  search: PeopleSearch
  isAdmin: boolean
  units: readonly UnitNode[]
  layer: GroupsLayer
  onChange: (next: Partial<PeopleSearch>) => void
}) {
  const team = tab === 'team'
  const levelsShown = levelsApply(search, isAdmin, tab, layer.coloured)
  const levels = search.levels ?? DEFAULT_LEVELS
  return (
    <DisplayMenu
      summary={team ? undefined : displaySummary(search, isAdmin)}
      sections={
        team
          ? [
              {
                key: 'who',
                label: 'Who',
                content: (
                  <AgentsSwitch checked={agentsShown(search)} forced={false} onChange={onChange} />
                ),
              },
            ]
          : [
              {
                key: 'who',
                label: 'Who',
                content: (
                  <WhoSection
                    search={search}
                    units={units}
                    outsideOption={tab === 'list'}
                    onChange={onChange}
                  />
                ),
              },
              {
                key: 'light',
                label: 'Light up',
                content: (
                  <LightUpSection
                    search={search}
                    isAdmin={isAdmin}
                    layer={layer}
                    onChange={onChange}
                  />
                ),
              },
            ]
      }
      grouping={
        levelsShown
          ? {
              label: 'Levels shown',
              items: LEVEL_CHOICES,
              value: String(levels),
              onChange: (value) => {
                const next = Number(value)
                onChange({ levels: next === DEFAULT_LEVELS ? undefined : next })
              },
            }
          : undefined
      }
      changed={displayChanged(search, isAdmin, tab, levelsShown)}
      onReset={() =>
        onChange(
          team
            ? { agents: undefined }
            : { ...DISPLAY_DEFAULTS, ...(levelsShown && { levels: undefined }) },
        )
      }
    />
  )
}
