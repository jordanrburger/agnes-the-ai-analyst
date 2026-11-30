import { Button, FormGroup, Label } from '@keboola/design'
import { useCallback } from 'react'
import type { ApiClient } from '../../../api/client'
import { unwrap } from '../../../api/errors'
import { ListRow } from '../../../patterns'
import { PersonPicker, personLabel, type PersonOption } from '../../../patterns/PersonPicker'

export const InviteesField = ({
  api,
  id,
  people,
  busy,
  error,
  onChange,
}: {
  api: ApiClient
  id: string
  people: readonly PersonOption[]
  busy: boolean
  error?: string
  onChange: (people: PersonOption[]) => void
}) => {
  const search = useCallback(
    async (term: string): Promise<PersonOption[]> =>
      (
        (await unwrap(api.GET('/api/artifacts/people', { params: { query: { q: term } } }))).data ??
        []
      ).map((person) => ({ id: person.user_id, email: person.email, name: person.name })),
    [api],
  )
  return (
    <FormGroup state={error ? 'error' : 'default'} className="tw:flex tw:flex-col tw:gap-2">
      <Label htmlFor={id}>People to invite</Label>
      <PersonPicker
        id={id}
        source="artifact-people"
        search={search}
        disabled={busy}
        taken={(person) => (people.some((p) => p.id === person.id) ? 'Already added' : null)}
        onChange={(person) => {
          if (person && !people.some((p) => p.id === person.id)) onChange([...people, person])
        }}
      />
      {people.length > 0 && (
        <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0">
          {people.map((person) => (
            <li key={person.id}>
              <ListRow
                interactive={false}
                title={personLabel(person)}
                sub={person.email}
                action={
                  <Button
                    variant="invisible"
                    size="small"
                    disabled={busy}
                    onClick={() => onChange(people.filter((p) => p.id !== person.id))}
                  >
                    Remove
                  </Button>
                }
              />
            </li>
          ))}
        </ul>
      )}
      {error && <FormGroup.Error role="alert">{error}</FormGroup.Error>}
    </FormGroup>
  )
}
