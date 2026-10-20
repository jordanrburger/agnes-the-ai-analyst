import { useCallback } from 'react'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import { PersonPicker, personLabel, type PersonOption } from '../../patterns/PersonPicker'

export interface OwnerChoice {
  id: string
  email: string
  label: string
}

const PAGE = 20

export interface OwnerPickerProps {
  api: ApiClient
  id: string
  value: OwnerChoice | null
  onChange: (choice: OwnerChoice | null) => void
  disabled?: boolean
}

export function OwnerPicker({ api, id, value, onChange, disabled }: OwnerPickerProps) {
  const search = useCallback(
    async (term: string): Promise<PersonOption[]> => {
      const people = await unwrap(
        api.GET('/api/users', { params: { query: { search: term, limit: PAGE, active: true } } }),
      )
      return people.map((person) => ({ id: person.id, email: person.email, name: person.name }))
    },
    [api],
  )

  return (
    <PersonPicker
      id={id}
      search={search}
      source="active-users"
      disabled={disabled}
      value={value ? { id: value.id, email: value.email, name: value.label } : null}
      nobodyMatches="Nobody matches. Only active people who have signed in once can own this."
      onChange={(person) =>
        onChange(person ? { id: person.id, email: person.email, label: personLabel(person) } : null)
      }
    />
  )
}
