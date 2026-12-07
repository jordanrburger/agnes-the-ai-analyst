import { Button, ButtonInline, FormGroup, Label } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import {
  FacetChips,
  FacetFilter,
  useFacetMenu,
  type Facet,
  type FacetSelection,
} from '../../../patterns'
import { fundingUsersKeys, type FundingUsersApi } from '../api/fundingUsers'
import type { Merchant } from '../api/merchants'
import { searchTerm, type PersonRef } from '../api/people'
import type { PaymentState } from '../api/purchases'
import { PAYMENT_STATE_TEXT, personLabel } from '../ui'
import {
  PAYMENT_STATES,
  PRESETS,
  isFiltered,
  validDate,
  type PurchaseIdKey,
  type PurchaseSearch,
} from './search'
import { matchesAllTerms } from '../../../patterns/quickFilter'

export type FilterNames = Partial<Record<PurchaseIdKey, Record<string, string>>>

export interface PurchaseFiltersProps {
  search: PurchaseSearch
  onChange: (search: PurchaseSearch) => void
  names: FilterNames
  onName: (key: PurchaseIdKey, id: string, name: string) => void
  fundingUsers: FundingUsersApi
  merchants: Merchant[] | undefined
}

interface PickerProps<T> {
  id: string
  label: string
  listLabel: string
  hint: string
  term: string
  onTerm: (term: string) => void
  options: T[] | undefined
  optionKey: (option: T) => string
  optionLabel: (option: T) => string
  optionTitle?: (option: T) => string | undefined
  onPick: (option: T) => void
}

function Picker<T>({
  id,
  label,
  listLabel,
  hint,
  term,
  onTerm,
  options,
  optionKey,
  optionLabel,
  optionTitle,
  onPick,
}: PickerProps<T>) {
  const hintId = `${id}-hint`
  return (
    <FormGroup>
      <Label htmlFor={id}>{label}</Label>
      <FormGroup.TextInput
        id={id}
        autoComplete="off"
        aria-describedby={hintId}
        value={term}
        onValueChange={onTerm}
      />
      <span id={hintId} className="tw:text-muted-foreground tw:text-sm">
        {hint}
      </span>
      {options !== undefined && (
        <ul aria-label={listLabel} className="tw:flex tw:flex-col tw:items-start tw:gap-1">
          {options.length === 0 && <li className="tw:text-muted-foreground">No matches</li>}
          {options.map((option) => (
            <li key={optionKey(option)}>
              <ButtonInline
                type="button"
                title={optionTitle?.(option)}
                onClick={() => {
                  onPick(option)
                  onTerm('')
                }}
              >
                {optionLabel(option)}
              </ButtonInline>
            </li>
          ))}
        </ul>
      )}
    </FormGroup>
  )
}

function merchantLabel(merchant: Merchant): string {
  const name = merchant.display_name || merchant.origin || merchant.id
  return merchant.display_name && merchant.origin ? `${name} (${merchant.origin})` : name
}

function merchantMatches(merchant: Merchant, term: string): boolean {
  return matchesAllTerms([merchant.display_name ?? '', merchant.origin ?? ''], term)
}

const FILTER_LABEL: Record<PurchaseIdKey, string> = {
  user: 'Person',
  agent: 'Agent',
  merchant: 'Merchant',
  mandate: 'Mandate',
}

const STATE_ROWS = PAYMENT_STATES.map((state) => ({ state }))

const STATE_FACET: Facet<{ state: PaymentState }> = {
  key: 'state',
  label: 'Payment state',
  values: (row) => [PAYMENT_STATE_TEXT[row.state]],
}

function stateSelection(states: PaymentState[] | undefined): FacetSelection {
  return states && states.length > 0 ? { state: states.map((s) => PAYMENT_STATE_TEXT[s]) } : {}
}

function statesFromSelection(selection: FacetSelection): PaymentState[] | undefined {
  const labels = selection.state ?? []
  const next = PAYMENT_STATES.filter((s) => labels.includes(PAYMENT_STATE_TEXT[s]))
  return next.length > 0 ? next : undefined
}

interface Chip {
  key: string
  label: string
  title?: string
  remove: PurchaseSearch
}

function filterChips(search: PurchaseSearch, names: FilterNames): Chip[] {
  const chips: Chip[] = []
  for (const key of ['user', 'agent', 'merchant', 'mandate'] as const) {
    const id = search[key]
    if (!id) continue
    const name = names[key]?.[id] ?? (key === 'user' ? undefined : id)
    chips.push({
      key,
      label: name ? `${FILTER_LABEL[key]}: ${name}` : FILTER_LABEL[key],
      title: key === 'user' ? id : undefined,
      remove: { ...search, [key]: undefined },
    })
  }
  if (search.since)
    chips.push({
      key: 'since',
      label: `From ${search.since}`,
      remove: { ...search, since: undefined },
    })
  if (search.until)
    chips.push({
      key: 'until',
      label: `To ${search.until}`,
      remove: { ...search, until: undefined },
    })
  return chips
}

export function PurchaseFilters({
  search,
  onChange,
  names,
  onName,
  fundingUsers,
  merchants,
}: PurchaseFiltersProps) {
  const [personTerm, setPersonTerm] = useState('')
  const [merchantTerm, setMerchantTerm] = useState('')
  const personQuery = searchTerm(personTerm)
  const people = useQuery({
    queryKey: fundingUsersKeys.search(personQuery ?? ''),
    queryFn: () => fundingUsers.search(personQuery ?? ''),
    enabled: personQuery !== null,
  })
  const merchantQuery = searchTerm(merchantTerm)
  const merchantOptions =
    merchantQuery === null || !merchants
      ? undefined
      : merchants.filter((m) => merchantMatches(m, merchantQuery)).slice(0, 10)
  const menu = useFacetMenu()
  const stateFacets = [STATE_FACET]
  const selection = stateSelection(search.state)
  const onSelection = (next: FacetSelection) =>
    onChange({ ...search, state: statesFromSelection(next) })
  const setDate = (key: 'since' | 'until') => (value: string) => {
    if (value === '') onChange({ ...search, [key]: undefined })
    else if (validDate(value)) onChange({ ...search, [key]: value })
  }
  const chips = filterChips(search, names)

  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <div role="group" aria-label="Presets" className="fbar" style={{ margin: 0 }}>
        <FacetFilter
          label="Filter purchases"
          facets={stateFacets}
          rows={STATE_ROWS}
          selection={selection}
          onChange={onSelection}
          menu={menu}
        />
        {PRESETS.map((preset) => (
          <Button
            key={preset.id}
            type="button"
            variant="secondary"
            size="small"
            onClick={() => onChange(preset.apply(search))}
          >
            {preset.label}
          </Button>
        ))}
        {isFiltered(search) && (
          <Button type="button" variant="secondary" size="small" onClick={() => onChange({})}>
            Clear filters
          </Button>
        )}
      </div>
      <div
        role="group"
        aria-label="Filter purchases"
        className="tw:flex tw:flex-wrap tw:items-start tw:gap-4"
      >
        <Picker<PersonRef>
          id="wallet-purchases-person"
          label="Person"
          listLabel="Matching people"
          hint="Funding Users, by name or email"
          term={personTerm}
          onTerm={setPersonTerm}
          options={personQuery === null ? undefined : people.data}
          optionKey={(p) => p.id}
          optionLabel={personLabel}
          optionTitle={(person) => (person.deleted ? person.id : undefined)}
          onPick={(p) => {
            onName('user', p.id, personLabel(p))
            onChange({ ...search, user: p.id })
          }}
        />
        <Picker<Merchant>
          id="wallet-purchases-merchant"
          label="Merchant"
          listLabel="Matching merchants"
          hint="By name or address"
          term={merchantTerm}
          onTerm={setMerchantTerm}
          options={merchantOptions}
          optionKey={(m) => m.id}
          optionLabel={merchantLabel}
          onPick={(m) => {
            onName('merchant', m.id, m.display_name || m.origin || m.id)
            onChange({ ...search, merchant: m.id })
          }}
        />
        <FormGroup>
          <Label htmlFor="wallet-purchases-since">From (UTC)</Label>
          <FormGroup.TextInput
            id="wallet-purchases-since"
            type="date"
            value={search.since?.slice(0, 10) ?? ''}
            onValueChange={setDate('since')}
          />
        </FormGroup>
        <FormGroup>
          <Label htmlFor="wallet-purchases-until">To (UTC, inclusive)</Label>
          <FormGroup.TextInput
            id="wallet-purchases-until"
            type="date"
            value={search.until?.slice(0, 10) ?? ''}
            onValueChange={setDate('until')}
          />
        </FormGroup>
      </div>
      <FacetChips
        facets={stateFacets}
        selection={selection}
        onChange={onSelection}
        onEdit={menu.openAt}
      />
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
                onClick={() => onChange(chip.remove)}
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
