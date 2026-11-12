import { useCallback, useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { PersonPicker, type PersonOption } from '../../patterns/PersonPicker'
import { workflowsApi } from './api'

export interface WorkflowPersonPickerProps {
  api: ApiClient
  id: string
  label: string
  value: PersonOption | null
  onChange: (person: PersonOption | null) => void
  taken?: (person: PersonOption) => string | null
}

export function WorkflowPersonPicker({
  api,
  id,
  label,
  value,
  onChange,
  taken,
}: WorkflowPersonPickerProps) {
  const client = useMemo(() => workflowsApi(api), [api])
  const search = useCallback(
    async (term: string): Promise<PersonOption[]> =>
      (await client.people(term)).map((person) => ({
        id: person.user_id,
        email: person.email,
        name: person.name,
      })),
    [client],
  )
  return (
    <PersonPicker
      id={id}
      aria-label={label}
      source="workflow-people"
      search={search}
      value={value}
      onChange={onChange}
      taken={taken}
    />
  )
}
