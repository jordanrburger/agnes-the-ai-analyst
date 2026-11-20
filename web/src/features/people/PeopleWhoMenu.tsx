import { Button, DropdownMenu } from '@keboola/design'
import { ChevronDown } from '@keboola/design/icons'
import { useState } from 'react'
import { ResourcePicker, type PickerItem } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { flattenUnits, unitParam, type UnitNode } from './model'
import {
  NOT_IN_DIRECTORY,
  NOT_IN_DIRECTORY_PARAM,
  type PeopleSearch,
  type PeopleWho,
} from './peopleView'
import { includeAgents } from './peopleScope'

type WhoChoice = 'all' | PeopleWho

const isChoice = (value: string): value is WhoChoice =>
  value === 'all' || value === 'mine' || value === 'unit'

export function whoLabel(search: PeopleSearch): string {
  if (search.who === 'mine') return 'My unit'
  if (search.who === 'unit')
    return search.unit === NOT_IN_DIRECTORY_PARAM ? NOT_IN_DIRECTORY : (search.unit ?? 'A unit')
  return 'Whole company'
}

export function PeopleWhoMenu({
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
  const forced = search.hl === 'agents' || search.hl === 'gaps'
  const items: PickerItem[] = [
    ...flattenUnits(units).map((unit) => ({
      id: unitParam(unit.unit_path),
      kind: 'unit',
      name: unitParam(unit.unit_path),
      meta: pluralize(unit.member_count, 'person', 'people'),
    })),
    ...(outsideOption
      ? [
          {
            id: NOT_IN_DIRECTORY_PARAM,
            kind: 'unit',
            name: NOT_IN_DIRECTORY,
            meta: 'Accounts only',
          },
        ]
      : []),
  ]
  return (
    <>
      <DropdownMenu>
        <DropdownMenu.Trigger asChild>
          <Button
            type="button"
            variant="invisible"
            size="small"
            aria-label={`Who: ${whoLabel(search)}`}
          >
            {`Who · ${whoLabel(search)}`}
            <ChevronDown aria-hidden size={14} />
          </Button>
        </DropdownMenu.Trigger>
        <DropdownMenu.Content align="start" className="tw:w-80">
          <DropdownMenu.Label>Whose cards to show</DropdownMenu.Label>
          <DropdownMenu.RadioGroup
            value={search.who ?? 'all'}
            onValueChange={(next: string) => {
              if (!isChoice(next)) return
              if (next === 'unit') setPicking(true)
              else onChange({ who: next === 'all' ? undefined : next, unit: undefined })
            }}
          >
            <DropdownMenu.RadioItem value="all" indicator="check" closeOnSelect>
              Whole company
            </DropdownMenu.RadioItem>
            <DropdownMenu.RadioItem value="mine" indicator="check" closeOnSelect>
              My unit
            </DropdownMenu.RadioItem>
            <DropdownMenu.RadioItem value="unit" indicator="check" closeOnSelect>
              {search.who === 'unit' ? whoLabel(search) : 'A unit you pick…'}
            </DropdownMenu.RadioItem>
          </DropdownMenu.RadioGroup>
          {search.who === 'unit' && (
            <DropdownMenu.Item onSelect={() => setPicking(true)}>
              Change the unit…
            </DropdownMenu.Item>
          )}
          <DropdownMenu.Separator />
          <DropdownMenu.CheckboxItem
            checked={includeAgents(search)}
            disabled={forced}
            onCheckedChange={(on: boolean) => onChange({ agents: on ? undefined : false })}
          >
            <span className="tw:flex tw:flex-col tw:gap-0.5 tw:py-0.5">
              <span>Include agents</span>
              {forced && (
                <span className="tw:text-xs tw:text-muted-foreground">
                  This highlight always shows agents.
                </span>
              )}
            </span>
          </DropdownMenu.CheckboxItem>
        </DropdownMenu.Content>
      </DropdownMenu>
      <ResourcePicker
        open={picking}
        single
        title="Pick a unit"
        source="people-units"
        noun={{ one: 'unit', other: 'units' }}
        kinds={[{ key: 'unit', label: 'Units', glyph: 'folder', items }]}
        submitLabel={() => 'Show this unit'}
        onSubmit={(chosen) => {
          const picked = chosen[0]
          if (picked) onChange({ who: 'unit', unit: picked.id })
          setPicking(false)
        }}
        onDismiss={() => setPicking(false)}
      />
    </>
  )
}
