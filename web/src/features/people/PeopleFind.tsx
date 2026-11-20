import { Button, Popover } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { DebouncedSearchInput } from '../../patterns'
import { matchesAllTerms } from '../../patterns/quickFilter'
import { peopleApi } from './api'
import { flattenUnits, personName, unitParam, type UnitNode } from './model'

export const FIND_LABEL = 'Find a person, unit or group'

const SUGGESTIONS = 5
const MIN_CHARS = 2

export function PeopleFind({
  q,
  people,
  units,
  onQuery,
  onPerson,
  onUnit,
  onGroup,
}: {
  q: string | undefined
  people: boolean
  units: readonly UnitNode[]
  onQuery: (next: string) => void
  onPerson: (email: string) => void
  onUnit: (unit: string) => void
  onGroup: (id: string) => void
}) {
  const term = q?.trim() ?? ''
  const [dismissed, setDismissed] = useState(false)
  useEffect(() => setDismissed(false), [term])
  const enabled = term.length >= MIN_CHARS
  const found = useQuery({
    queryKey: ['people', 'find', 'people', term],
    queryFn: () => peopleApi.search({ q: term, limit: SUGGESTIONS }),
    enabled: enabled && people,
  })
  const groups = useQuery({
    queryKey: ['people', 'find', 'groups', term],
    queryFn: () => peopleApi.groups({ q: term, limit: SUGGESTIONS }),
    enabled,
  })
  const persons = (found.data?.data ?? []).filter((row) => row.kind === 'person' && row.email)
  const unitHits = enabled
    ? flattenUnits(units)
        .map((unit) => unitParam(unit.unit_path))
        .filter((path) => matchesAllTerms(path, term))
        .slice(0, SUGGESTIONS)
    : []
  const groupHits = groups.data?.data ?? []
  const any = persons.length + unitHits.length + groupHits.length > 0
  return (
    <Popover
      open={enabled && any && !dismissed}
      onOpenChange={(open) => !open && setDismissed(true)}
    >
      <Popover.Anchor asChild>
        <div className="index-toolbar__search">
          <DebouncedSearchInput
            q={q}
            label={FIND_LABEL}
            placeholder={FIND_LABEL}
            onCommit={onQuery}
          />
        </div>
      </Popover.Anchor>
      <Popover.Content
        align="start"
        collisionPadding={16}
        className="tw:w-96 tw:p-2"
        aria-label="Matches"
        onOpenAutoFocus={(event: Event) => event.preventDefault()}
      >
        <div className="tw:flex tw:flex-col tw:gap-2">
          {persons.length > 0 && (
            <section aria-label="People" className="tw:flex tw:flex-col">
              <h4 className="tw:m-0 tw:px-2 tw:text-xs tw:font-semibold tw:text-muted-foreground">
                People
              </h4>
              {persons.map((row) => (
                <Button
                  key={row.key}
                  variant="invisible"
                  className="tw:justify-start"
                  onClick={() => onPerson(row.email ?? row.key)}
                >
                  {personName({ email: row.email ?? row.key, name: row.name })}
                </Button>
              ))}
            </section>
          )}
          {unitHits.length > 0 && (
            <section aria-label="Units" className="tw:flex tw:flex-col">
              <h4 className="tw:m-0 tw:px-2 tw:text-xs tw:font-semibold tw:text-muted-foreground">
                Units
              </h4>
              {unitHits.map((path) => (
                <Button
                  key={path}
                  variant="invisible"
                  className="tw:justify-start"
                  onClick={() => onUnit(path)}
                >
                  {path}
                </Button>
              ))}
            </section>
          )}
          {groupHits.length > 0 && (
            <section aria-label="Groups" className="tw:flex tw:flex-col">
              <h4 className="tw:m-0 tw:px-2 tw:text-xs tw:font-semibold tw:text-muted-foreground">
                Groups
              </h4>
              {groupHits.map((row) => (
                <Button
                  key={row.id}
                  variant="invisible"
                  className="tw:justify-start"
                  onClick={() => onGroup(row.id)}
                >
                  {row.label}
                </Button>
              ))}
            </section>
          )}
        </div>
      </Popover.Content>
    </Popover>
  )
}
