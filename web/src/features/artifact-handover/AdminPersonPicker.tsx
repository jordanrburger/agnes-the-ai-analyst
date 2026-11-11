import { useCallback, useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { PersonPicker, type PersonOption } from '../../patterns/PersonPicker'
import { handoverApi } from './api'

type FoundPerson = PersonOption & { active: boolean }

export function AdminPersonPicker({
  api,
  id,
  label,
  value,
  onChange,
  taken,
  placeholder,
}: {
  api: ApiClient
  id: string
  label: string
  value: PersonOption | null
  onChange: (person: PersonOption | null) => void
  taken?: (person: PersonOption) => string | null
  placeholder?: string
}) {
  const client = useMemo(() => handoverApi(api), [api])
  const search = useCallback(
    async (term: string): Promise<FoundPerson[]> =>
      (await client.people(term)).map((user) => ({
        id: user.id,
        email: user.email,
        name: user.name,
        active: user.active !== false,
      })),
    [client],
  )
  return (
    <PersonPicker
      id={id}
      aria-label={label}
      placeholder={placeholder}
      source="artifact-handover-people"
      search={search}
      value={value}
      onChange={onChange}
      taken={(person) =>
        taken?.(person) ?? ((person as FoundPerson).active === false ? 'Deactivated' : null)
      }
    />
  )
}
