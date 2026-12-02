import { useCallback } from 'react'
import { PersonPicker, type PersonOption } from '../../patterns/PersonPicker'
import { peopleApi } from '../people/api'

const PICKER_LIMIT = 10
const BROWSE_LIMIT = 200

export function DirectoryPersonPicker({
  id,
  label,
  value,
  onChange,
  disabled,
}: {
  id: string
  label: string
  value: PersonOption | null
  onChange: (person: PersonOption | null) => void
  disabled?: boolean
}) {
  const search = useCallback(async (term: string): Promise<PersonOption[]> => {
    const found = await peopleApi.search({ q: term, limit: term ? PICKER_LIMIT : BROWSE_LIMIT })
    return found.data.flatMap((row) =>
      row.kind === 'person' && row.email
        ? [{ id: row.email, email: row.email, name: row.name }]
        : [],
    )
  }, [])
  return (
    <PersonPicker
      id={id}
      aria-label={label}
      source="admin-directory-people"
      search={search}
      value={value}
      onChange={onChange}
      disabled={disabled}
      browse
    />
  )
}
