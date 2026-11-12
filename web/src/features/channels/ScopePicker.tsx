import { Checkbox } from '@keboola/design'
import { LongList, StateView, matchesAllTerms } from '../../patterns'
import type { ScopeOptions, ScopePick, ScopeType } from './api'
import { pluralize } from '../../patterns/pluralize'

interface Choice {
  type: ScopeType
  id: string
  name: string
  hint?: string
}

interface Group {
  type: ScopeType
  title: string
  noun: { one: string; other: string }
  choices: Choice[]
}

export function scopeKey(pick: ScopePick): string {
  return `${pick.type}:${pick.id}`
}

export function picksFrom(selected: ReadonlySet<string>): ScopePick[] {
  return [...selected].map((key) => {
    const at = key.indexOf(':')
    return { type: key.slice(0, at) as ScopeType, id: key.slice(at + 1) }
  })
}

function groupsOf(options: ScopeOptions): Group[] {
  return [
    {
      type: 'data_package',
      title: 'Data packages',
      noun: { one: 'data package', other: 'data packages' },
      choices: options.data_packages.map((p) => ({
        type: 'data_package',
        id: p.id,
        name: p.name,
        hint: pluralize(p.table_count, 'table'),
      })),
    },
    {
      type: 'table',
      title: 'Tables',
      noun: { one: 'table', other: 'tables' },
      choices: options.tables.map((t) => ({ type: 'table', id: t.id, name: t.name })),
    },
    {
      type: 'collection',
      title: 'Collections',
      noun: { one: 'collection', other: 'collections' },
      choices: options.collections.map((c) => ({ type: 'collection', id: c.id, name: c.name })),
    },
  ].filter((g) => g.choices.length > 0) as Group[]
}

export interface ScopePickerProps {
  options: ScopeOptions
  selected: ReadonlySet<string>
  onChange: (next: ReadonlySet<string>) => void
}

export function ScopePicker({ options, selected, onChange }: ScopePickerProps) {
  const groups = groupsOf(options)
  if (groups.length === 0) {
    return (
      <StateView
        state="empty"
        message="No data to choose from: this agent and you do not both reach any data that is free of row-level or per-document restrictions. You can still create the channel; the agent then works without tables or collections."
      />
    )
  }
  const toggle = (choice: Choice, on: boolean) => {
    const next = new Set(selected)
    const key = scopeKey(choice)
    if (on) next.add(key)
    else next.delete(key)
    onChange(next)
  }
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      {groups.map((group) => (
        <section key={group.type} aria-label={group.title}>
          <h3 className="tw:m-0 tw:mb-2 tw:text-sm tw:font-semibold">{group.title}</h3>
          <LongList
            rows={group.choices}
            noun={group.noun}
            searchFrom={5}
            matches={(row, term) => matchesAllTerms([row.name, row.id], term)}
          >
            {(visible, state) =>
              state === 'nothing_found' ? (
                <StateView
                  state="nothing_found"
                  message={`No ${group.noun.one} matches that search.`}
                />
              ) : (
                <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0">
                  {visible.map((choice) => (
                    <li key={scopeKey(choice)}>
                      <Checkbox
                        aria-label={`Use ${choice.name}`}
                        checked={selected.has(scopeKey(choice))}
                        description={choice.hint}
                        onCheckedChange={(on) => toggle(choice, on === true)}
                      >
                        {choice.name}
                      </Checkbox>
                    </li>
                  ))}
                </ul>
              )
            }
          </LongList>
        </section>
      ))}
    </div>
  )
}
