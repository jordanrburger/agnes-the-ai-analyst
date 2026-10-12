import { Combobox } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'

export interface OwnerChoice {
  id: string
  email: string
  label: string
}

const MIN_CHARS = 2
const PAGE = 20
const SETTLE_MS = 250

export interface OwnerPickerProps {
  api: ApiClient
  id: string
  value: OwnerChoice | null
  onChange: (choice: OwnerChoice | null) => void
  disabled?: boolean
}

export function OwnerPicker({ api, id, value, onChange, disabled }: OwnerPickerProps) {
  const [typed, setTyped] = useState('')
  const [term, setTerm] = useState('')

  useEffect(() => {
    const timer = window.setTimeout(() => setTerm(typed.trim()), SETTLE_MS)
    return () => window.clearTimeout(timer)
  }, [typed])

  const searching = term.length >= MIN_CHARS
  const people = useQuery({
    queryKey: ['owner-picker', 'users', term],
    queryFn: () =>
      unwrap(api.GET('/api/users', { params: { query: { search: term, limit: PAGE } } })),
    enabled: searching,
  })

  const items: OwnerChoice[] = searching
    ? (people.data ?? [])
        .filter((person) => person.active !== false)
        .map((person) => ({
          id: person.id,
          email: person.email,
          label: person.name || person.email,
        }))
    : []

  const empty = people.isError
    ? 'The search failed. Try again.'
    : typed.trim().length < MIN_CHARS
      ? `Type at least ${MIN_CHARS} letters of a name or email.`
      : people.isFetching || term !== typed.trim()
        ? 'Searching…'
        : 'Nobody matches. Only active people who have signed in once can own this.'

  return (
    <Combobox<OwnerChoice>
      id={id}
      sizing="medium"
      placeholder="Search people by name or email"
      disabled={disabled}
      items={items}
      value={value}
      filter={null}
      itemToStringLabel={(choice) => choice.label}
      isItemEqualToValue={(a, b) => a.id === b.id}
      itemToLabel={(choice) =>
        choice.label !== choice.email ? (
          <span className="tw:flex tw:flex-col">
            <span>{choice.label}</span>
            <span className="tw:text-xs tw:text-muted-foreground">{choice.email}</span>
          </span>
        ) : (
          choice.label
        )
      }
      empty={empty}
      onQueryChange={setTyped}
      onValueChange={(choice) => onChange(choice)}
    />
  )
}
