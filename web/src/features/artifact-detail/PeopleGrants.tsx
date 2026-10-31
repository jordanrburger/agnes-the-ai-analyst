import { Button, Combobox, Select } from '@keboola/design'
import { Search } from '@keboola/design/icons'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useId, useState } from 'react'
import { Note } from '../../patterns'
import { toast } from '../../patterns/toast'
import { KEYS, type ArtifactDetailApi, type PersonMatch, type ShareState } from './api'
import { ROLE_ITEMS, addPersonProblem, peopleBody, refusalText, type Person } from './access'

export interface PeopleGrantsProps {
  client: ArtifactDetailApi
  artifactId: string
  state: ShareState
  onDirtyChange?: (dirty: boolean) => void
}

const MIN_QUERY = 2

const personFrom = (state: ShareState): Person[] =>
  (state.users ?? []).map((u) => ({
    email: u.email ?? '',
    name: u.name || u.email || '',
    level: u.level || 'read',
  }))

export function PeopleGrants({ client, artifactId, state, onDirtyChange }: PeopleGrantsProps) {
  const queryClient = useQueryClient()
  const searchId = useId()
  const [people, setPeople] = useState<Person[]>(() => personFrom(state))
  const [query, setQuery] = useState('')
  const [pickerKey, setPickerKey] = useState(0)
  const [problem, setProblem] = useState<string | null>(null)
  const [dirty, setDirty] = useState(false)
  useEffect(() => onDirtyChange?.(dirty), [dirty, onDirtyChange])
  const term = query.trim()
  const matches = useQuery({
    queryKey: ['artifact-detail', 'people-search', term],
    queryFn: () => client.searchPeople(term),
    enabled: term.length >= MIN_QUERY,
  })
  const save = useMutation({
    mutationFn: () => client.setPeople(artifactId, peopleBody(people)),
    onSuccess: () => {
      toast.success('People access saved')
      setDirty(false)
      void queryClient.invalidateQueries({ queryKey: KEYS.share(artifactId) })
    },
    onError: (error) =>
      setProblem(`Could not save the people: ${refusalText(undefined, error.message)}`),
  })
  const change = (next: Person[]) => {
    setPeople(next)
    setDirty(true)
    setProblem(null)
  }
  const add = (match: PersonMatch) => {
    const refused = addPersonProblem(people, match.email)
    if (refused) return setProblem(refused)
    change([...people, { email: match.email, name: match.name || match.email, level: 'read' }])
    setQuery('')
    setPickerKey((k) => k + 1)
  }
  const searchError = matches.error?.message.includes('429')
    ? 'Too many searches, try again in a minute.'
    : null

  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <p className="tw:m-0 tw:font-semibold">People with access</p>
      {people.length === 0 ? (
        <p className="tw:m-0 tw:text-muted-foreground">Not shared with any person directly yet.</p>
      ) : (
        people.map((person) => (
          <div key={person.email} className="tw:flex tw:items-center tw:gap-2">
            <span className="tw:flex tw:min-w-0 tw:flex-1 tw:flex-col">
              <span className="tw:truncate">{person.name}</span>
              {person.name !== person.email && (
                <span className="tw:truncate tw:text-xs tw:text-muted-foreground">
                  {person.email}
                </span>
              )}
            </span>
            <Select
              aria-label={`Role for ${person.email}`}
              items={ROLE_ITEMS}
              value={person.level}
              onValueChange={(level) =>
                level && change(people.map((p) => (p.email === person.email ? { ...p, level } : p)))
              }
            />
            <Button
              variant="danger"
              size="small"
              onClick={() => change(people.filter((p) => p.email !== person.email))}
            >
              Remove
            </Button>
          </div>
        ))
      )}
      <Combobox<PersonMatch>
        key={pickerKey}
        id={searchId}
        aria-label="Add a person"
        prefix={<Search aria-hidden size={16} />}
        placeholder="Add a person by name or email"
        items={matches.data ?? []}
        value={null}
        allowClear={false}
        filter={null}
        itemToStringLabel={(m) => `${m.name || m.email} <${m.email}>`}
        isItemEqualToValue={(a, b) => a.user_id === b.user_id}
        itemToLabel={(m) => `${m.name || m.email} <${m.email}>`}
        empty={
          term.length < MIN_QUERY
            ? 'Type at least 2 characters.'
            : (searchError ?? `No person matches “${term}”.`)
        }
        onQueryChange={setQuery}
        onValueChange={(m) => m && add(m)}
      />
      <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
        A person added here gets Reader access; change the role before saving.
      </p>
      {problem && (
        <Note tone="danger" role="alert">
          {problem}
        </Note>
      )}
      {dirty && (
        <div className="tw:flex tw:items-center tw:gap-2">
          <Button size="small" disabled={save.isPending} onClick={() => save.mutate()}>
            {save.isPending ? 'Saving…' : 'Save people'}
          </Button>
          <span className="tw:text-muted-foreground">Unsaved changes.</span>
        </div>
      )}
    </div>
  )
}
