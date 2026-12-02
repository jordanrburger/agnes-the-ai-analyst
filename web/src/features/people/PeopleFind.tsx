import { Button, Popover } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import {
  useEffect,
  useId,
  useRef,
  useState,
  type FocusEvent,
  type KeyboardEvent,
  type Ref,
} from 'react'
import {
  DebouncedSearchInput,
  ListRow,
  StateView,
  matchesAllTerms,
  pluralize,
} from '../../patterns'
import { peopleApi } from './api'
import { flattenUnits, personName, unitParam, type UnitNode } from './model'

export const FIND_LABEL = 'Find a person, unit or group'
export const FIND_NOTHING = 'No people, units or groups match.'

const SUGGESTIONS = 5
const MIN_CHARS = 2

interface Suggestion {
  key: string
  title: string
  sub?: string
  pick: () => void
}

interface SuggestionGroup {
  label: string
  kind: string
  options: Suggestion[]
}

export function PeopleFind({
  q,
  people,
  units,
  onQuery,
  onPerson,
  onUnit,
  onGroup,
  inputRef,
}: {
  q: string | undefined
  people: boolean
  units: readonly UnitNode[]
  inputRef?: Ref<HTMLInputElement>
  onQuery: (next: string) => void
  onPerson: (email: string) => void
  onUnit: (unit: string) => void
  onGroup: (id: string, label: string) => void
}) {
  const listId = useId()
  const box = useRef<HTMLDivElement>(null)
  const term = q?.trim() ?? ''
  const [focused, setFocused] = useState(false)
  const [dismissed, setDismissed] = useState<string | null>(null)
  const [active, setActive] = useState<{ term: string; key: string } | null>(null)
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
  const sections: SuggestionGroup[] = [
    {
      label: 'People',
      kind: 'Person',
      options: persons.map((row) => {
        const email = row.email ?? row.key
        const name = personName({ email, name: row.name })
        return {
          key: `person:${email}`,
          title: name,
          sub: row.title?.trim() || (name !== email ? email : undefined),
          pick: () => onPerson(email),
        }
      }),
    },
    {
      label: 'Units',
      kind: 'Unit',
      options: unitHits.map((path) => ({
        key: `unit:${path}`,
        title: path,
        pick: () => onUnit(path),
      })),
    },
    {
      label: 'Groups',
      kind: 'Group',
      options: (groups.data?.data ?? []).map((row) => ({
        key: `group:${row.id}`,
        title: row.label,
        sub: pluralize(row.member_count, 'member'),
        pick: () => onGroup(row.id, row.label),
      })),
    },
  ].filter((section) => section.options.length > 0)
  const options = sections.flatMap((section) => section.options)
  const loading = found.isLoading || groups.isLoading
  const failed = options.length === 0 && !loading && (found.isError || groups.isError)
  const nothing = people && options.length === 0 && !loading && !failed
  const open = focused && enabled && dismissed !== term && (options.length > 0 || failed || nothing)
  const listed = open && options.length > 0
  const activeKey =
    listed && active?.term === term && options.some((option) => option.key === active.key)
      ? active.key
      : null
  const at = activeKey ? options.findIndex((option) => option.key === activeKey) : -1
  const optionId = (index: number) => `${listId}-${index}`

  useEffect(() => {
    if (at >= 0) document.getElementById(`${listId}-${at}`)?.scrollIntoView({ block: 'nearest' })
  }, [at, listId])

  const close = () => setDismissed(term)
  const pick = (option: Suggestion) => {
    close()
    setActive(null)
    option.pick()
  }
  const move = (step: 1 | -1) => {
    const next =
      at < 0 ? (step > 0 ? 0 : options.length - 1) : (at + step + options.length) % options.length
    const option = options[next]
    if (option) setActive({ term, key: option.key })
  }
  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      if (!enabled || options.length === 0) return
      event.preventDefault()
      if (!open) setDismissed(null)
      move(event.key === 'ArrowDown' ? 1 : -1)
      return
    }
    if (event.key === 'Enter' && listed) {
      const option = options[at]
      if (!option) return
      event.preventDefault()
      pick(option)
      return
    }
    if (event.key === 'Escape' && open) {
      event.preventDefault()
      close()
    }
  }
  const crosses = (event: FocusEvent<HTMLDivElement>) =>
    !(event.relatedTarget instanceof Node && event.currentTarget.contains(event.relatedTarget))
  const retry = () => {
    if (found.isError) void found.refetch()
    if (groups.isError) void groups.refetch()
  }
  const spoken = listed
    ? pluralize(options.length, 'match', 'matches')
    : open && failed
      ? 'The search failed.'
      : open && nothing
        ? FIND_NOTHING
        : ''

  return (
    <Popover open={open} onOpenChange={(next) => !next && close()}>
      <Popover.Anchor asChild>
        <div
          ref={box}
          className="tw:min-w-52 tw:max-w-sm tw:flex-1"
          onFocus={(event) => {
            if (!crosses(event)) return
            setFocused(true)
            setDismissed(null)
          }}
          onBlur={(event) => crosses(event) && setFocused(false)}
        >
          <DebouncedSearchInput
            q={q}
            label={FIND_LABEL}
            placeholder={FIND_LABEL}
            inputRef={inputRef}
            suggestions={{
              listId,
              open: listed,
              activeId: at >= 0 ? optionId(at) : undefined,
              onKeyDown,
            }}
            onCommit={onQuery}
          />
          <span className="tw:sr-only" role="status" aria-live="polite">
            {spoken}
          </span>
        </div>
      </Popover.Anchor>
      <Popover.Content
        align="start"
        collisionPadding={16}
        matchTriggerWidth
        aria-label="Matches"
        onOpenAutoFocus={(event: Event) => event.preventDefault()}
        onInteractOutside={(event: Event) => {
          if (event.target instanceof Node && box.current?.contains(event.target))
            event.preventDefault()
        }}
      >
        <div className="tw:p-2" onMouseDown={(event) => event.preventDefault()}>
          {listed ? (
            <div id={listId} role="listbox" aria-label="Matches">
              {sections.map((section) => (
                <div key={section.label} role="group" aria-label={section.label}>
                  {section.options.map((option) => {
                    const index = options.indexOf(option)
                    return (
                      <ListRow
                        key={option.key}
                        id={optionId(index)}
                        role="option"
                        tabIndex={-1}
                        selected={index === at}
                        title={option.title}
                        sub={option.sub}
                        meta={section.kind}
                        onMouseMove={() => index !== at && setActive({ term, key: option.key })}
                        onClick={() => pick(option)}
                      />
                    )
                  })}
                </div>
              ))}
            </div>
          ) : failed ? (
            <StateView
              state="failed"
              message="The search failed."
              action={
                <Button type="button" variant="secondary" size="small" onClick={retry}>
                  Try again
                </Button>
              }
            />
          ) : (
            <StateView state="nothing_found" message={FIND_NOTHING} />
          )}
        </div>
      </Popover.Content>
    </Popover>
  )
}
