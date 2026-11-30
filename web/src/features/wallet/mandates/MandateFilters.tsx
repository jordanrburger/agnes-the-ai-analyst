import { Button, ButtonInline, FormGroup, Label } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { fundingUsersKeys, type FundingUsersApi } from '../api/fundingUsers'
import { ExclusiveFacetFilter, type ExclusiveFacet } from '../../../patterns'
import { searchTerm } from '../api/people'
import { personLabel } from '../ui'
import { MANDATE_STATUS_TEXT } from './columns'
import {
  MANDATE_ID_KEYS,
  MANDATE_STATUSES,
  isMandateFiltered,
  type MandateIdKey,
  type MandateSearch,
} from './search'

export type MandateFilterNames = Partial<Record<MandateIdKey, Record<string, string>>>

export interface MandateFiltersProps {
  search: MandateSearch
  onChange: (search: MandateSearch) => void
  names: MandateFilterNames
  onName: (key: MandateIdKey, id: string, name: string) => void
  fundingUsers: FundingUsersApi
}

const FILTER_LABEL: Record<MandateIdKey, string> = {
  user: 'Person',
  agent: 'Agent',
  mandate: 'Mandate',
}

const STATUS_FACET: ExclusiveFacet = {
  key: 'status',
  label: 'Status',
  defaultValue: 'all',
  options: [
    { value: 'all', label: 'All' },
    ...MANDATE_STATUSES.map((value) => ({ value, label: MANDATE_STATUS_TEXT[value] })),
  ],
}

export function MandateFilters({
  search,
  onChange,
  names,
  onName,
  fundingUsers,
}: MandateFiltersProps) {
  const [term, setTerm] = useState('')
  const query = searchTerm(term)
  const people = useQuery({
    queryKey: fundingUsersKeys.search(query ?? ''),
    queryFn: () => fundingUsers.search(query ?? ''),
    enabled: query !== null,
  })
  const chips = MANDATE_ID_KEYS.flatMap((key) => {
    const id = search[key]
    if (!id) return []
    const name = names[key]?.[id] ?? (key === 'user' ? undefined : id)
    return [
      {
        key,
        label: name ? `${FILTER_LABEL[key]}: ${name}` : FILTER_LABEL[key],
        title: key === 'user' ? id : undefined,
      },
    ]
  })

  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <div
        role="group"
        aria-label="Filter mandates"
        className="tw:flex tw:flex-wrap tw:items-start tw:gap-4"
      >
        <ExclusiveFacetFilter
          facet={STATUS_FACET}
          value={search.status ?? 'all'}
          onChange={(next) => {
            const status = MANDATE_STATUSES.find((s) => s === next)
            if (status !== search.status) onChange({ ...search, status })
          }}
        />
        <FormGroup>
          <Label htmlFor="wallet-mandates-person">Person</Label>
          <FormGroup.TextInput
            id="wallet-mandates-person"
            autoComplete="off"
            aria-describedby="wallet-mandates-person-hint"
            value={term}
            onValueChange={setTerm}
          />
          <span id="wallet-mandates-person-hint" className="tw:text-muted-foreground tw:text-sm">
            Funding Users, by name or email
          </span>
          {query !== null && people.data && (
            <ul
              aria-label="Matching people"
              className="tw:flex tw:flex-col tw:items-start tw:gap-1"
            >
              {people.data.length === 0 && <li className="tw:text-muted-foreground">No matches</li>}
              {people.data.map((person) => (
                <li key={person.id}>
                  <ButtonInline
                    type="button"
                    title={person.deleted ? person.id : undefined}
                    onClick={() => {
                      onName('user', person.id, personLabel(person))
                      onChange({ ...search, user: person.id })
                      setTerm('')
                    }}
                  >
                    {personLabel(person)}
                  </ButtonInline>
                </li>
              ))}
            </ul>
          )}
        </FormGroup>
        {isMandateFiltered(search) && (
          <Button type="button" variant="secondary" size="small" onClick={() => onChange({})}>
            Clear filters
          </Button>
        )}
      </div>
      {chips.length > 0 && (
        <ul aria-label="Active filters" className="tw:flex tw:flex-wrap tw:gap-2">
          {chips.map((chip) => (
            <li key={chip.key}>
              <Button
                type="button"
                variant="secondary"
                size="small"
                title={chip.title}
                aria-label={`Remove filter ${chip.label}`}
                onClick={() => onChange({ ...search, [chip.key]: undefined })}
              >
                {chip.label} <span aria-hidden="true">×</span>
              </Button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
