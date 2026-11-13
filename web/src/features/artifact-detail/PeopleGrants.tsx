import { Combobox, Label, Select } from '@keboola/design'
import { Search, XIcon } from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import { useId, useState } from 'react'
import {
  IconButton,
  LongList,
  Note,
  QUICK_FILTER_THRESHOLD,
  StateView,
  matchesAllTerms,
} from '../../patterns'
import type { PeopleEditor } from '../share-dialog/ShareDialog'
import type { ArtifactDetailApi, PersonMatch } from './api'
import { ROLE_ITEMS, addPersonProblem } from './access'
import { AccessEndField, endedAccess } from './AccessEndField'

export interface PeopleGrantsProps {
  client: ArtifactDetailApi
  editor: PeopleEditor
}

const MIN_QUERY = 2

export function PeopleGrants({ client, editor }: PeopleGrantsProps) {
  const searchId = useId()
  const [query, setQuery] = useState('')
  const [pickerKey, setPickerKey] = useState(0)
  const [problem, setProblem] = useState<string | null>(null)
  const term = query.trim()
  const matches = useQuery({
    queryKey: ['artifact-detail', 'people-search', term],
    queryFn: () => client.searchPeople(term),
    enabled: term.length >= MIN_QUERY,
  })
  const add = (match: PersonMatch) => {
    const refused = addPersonProblem(editor.people, match.email)
    if (refused) return setProblem(refused)
    setProblem(null)
    editor.add({
      id: match.user_id,
      email: match.email,
      name: match.name || match.email,
      level: 'read',
    })
    setQuery('')
    setPickerKey((k) => k + 1)
  }
  const searchError = matches.error?.message.includes('429')
    ? 'Too many searches, try again in a minute.'
    : null

  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <Label
        htmlFor={searchId}
        className="tw:block tw:text-xs tw:font-semibold"
        style={{ color: 'var(--ds-text-secondary)' }}
      >
        Add a person
      </Label>
      <Combobox<PersonMatch>
        key={pickerKey}
        id={searchId}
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
      {problem && (
        <Note tone="danger" role="alert">
          {problem}
        </Note>
      )}
      {editor.people.length > 0 && (
        <h3
          className="tw:m-0 tw:mt-3 tw:text-xs tw:font-semibold"
          style={{ color: 'var(--ds-text-secondary)' }}
        >
          People with access
        </h3>
      )}
      {editor.people.length > 0 && (
        <LongList
          rows={editor.people}
          noun={{ one: 'person', other: 'people' }}
          searchFrom={QUICK_FILTER_THRESHOLD}
          matches={(person, term) => matchesAllTerms([person.name, person.email], term)}
        >
          {(visible, state) =>
            state === 'nothing_found' ? (
              <StateView state="nothing_found" message="No person with access matches." />
            ) : (
              visible.map((person) => {
                const ended = endedAccess(person.endsAt)
                return (
                  <div key={person.id} className="share-row tw:flex tw:flex-col tw:gap-1">
                    <div className="tw:flex tw:items-center tw:gap-2">
                      <span className="tw:flex tw:min-w-0 tw:flex-1 tw:flex-col">
                        <span
                          className="tw:truncate"
                          title={person.name}
                          style={ended ? { color: 'var(--ds-text-muted)' } : undefined}
                        >
                          {person.name}
                        </span>
                        {person.email && person.name !== person.email && (
                          <span
                            className="tw:truncate tw:text-xs tw:text-muted-foreground"
                            title={person.email}
                          >
                            {person.email}
                          </span>
                        )}
                      </span>
                      <span className="tw:flex tw:shrink-0 tw:items-center tw:gap-2">
                        {!ended && (
                          <Select
                            aria-label={`Role for ${person.name}`}
                            items={ROLE_ITEMS}
                            value={person.level}
                            onValueChange={(level) => level && editor.setLevel(person.id, level)}
                          />
                        )}
                        <span className="share-row__remove">
                          <IconButton
                            label={`Remove ${person.name}`}
                            variant="invisible"
                            size="icon-sm"
                            onClick={() => editor.remove(person.id)}
                          >
                            <XIcon aria-hidden size={16} />
                          </IconButton>
                        </span>
                      </span>
                    </div>
                    <AccessEndField
                      target={person.name}
                      endsAt={person.endsAt ?? null}
                      onChange={(endsAt) => editor.setEnds(person.id, endsAt)}
                    />
                  </div>
                )
              })
            )
          }
        </LongList>
      )}
    </div>
  )
}
