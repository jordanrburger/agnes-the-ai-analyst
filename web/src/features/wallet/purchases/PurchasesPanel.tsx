import { Button, FormGroup, Label, Select, type SelectItem } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { IndexSection, Note } from '../../../patterns'
import {
  EMPTY_FILTERS,
  PURCHASE_LIMIT,
  purchasesCsvUrl,
  purchasesKeys,
  type PurchaseFilters,
  type PurchasesApi,
} from '../api/purchases'
import { errorText } from '../format'
import { PURCHASE_COLUMNS } from './columns'

const ANY_STATE = 'any'

const STATE_ITEMS: SelectItem[] = [
  { value: ANY_STATE, label: 'Any state' },
  { value: 'reserved', label: 'Reserved' },
  { value: 'signed', label: 'Signed' },
  { value: 'settled', label: 'Settled' },
  { value: 'released', label: 'Released' },
  { value: 'refused', label: 'Refused' },
]

const TEXT_FILTERS: { key: keyof PurchaseFilters; label: string }[] = [
  { key: 'user_id', label: 'User' },
  { key: 'agent_id', label: 'Agent' },
  { key: 'merchant_id', label: 'Merchant' },
  { key: 'mandate_id', label: 'Mandate' },
]

export function PurchasesPanel({ client }: { client: PurchasesApi }) {
  const [draft, setDraft] = useState<PurchaseFilters>(EMPTY_FILTERS)
  const [applied, setApplied] = useState<PurchaseFilters>(EMPTY_FILTERS)
  const purchases = useQuery({
    queryKey: purchasesKeys.list(applied),
    queryFn: () => client.list(applied),
  })
  const capped = purchases.data ? !purchases.data.last_page : false
  const set = (key: keyof PurchaseFilters) => (value: string) =>
    setDraft((current) => ({ ...current, [key]: value }))

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <form
        aria-label="Filter purchases"
        className="tw:flex tw:flex-wrap tw:items-end tw:gap-3"
        onSubmit={(e) => {
          e.preventDefault()
          setApplied(draft)
        }}
      >
        {TEXT_FILTERS.map(({ key, label }) => (
          <FormGroup key={key}>
            <Label htmlFor={`wallet-filter-${key}`}>{label}</Label>
            <FormGroup.TextInput
              id={`wallet-filter-${key}`}
              autoComplete="off"
              value={draft[key]}
              onValueChange={set(key)}
            />
          </FormGroup>
        ))}
        <FormGroup>
          <Label htmlFor="wallet-filter-state">State</Label>
          <Select
            id="wallet-filter-state"
            aria-label="State"
            sizing="small"
            items={STATE_ITEMS}
            value={draft.state || ANY_STATE}
            onValueChange={(value) => set('state')(value === ANY_STATE ? '' : value)}
          />
        </FormGroup>
        <FormGroup>
          <Label htmlFor="wallet-filter-since">From</Label>
          <FormGroup.TextInput
            id="wallet-filter-since"
            type="date"
            value={draft.since}
            onValueChange={set('since')}
          />
        </FormGroup>
        <FormGroup>
          <Label htmlFor="wallet-filter-to">To</Label>
          <FormGroup.TextInput
            id="wallet-filter-to"
            type="date"
            value={draft.to}
            onValueChange={set('to')}
          />
        </FormGroup>
        <Button type="submit" variant="primary">
          Apply filters
        </Button>
        <Button
          type="button"
          variant="outline"
          onClick={() => {
            setDraft(EMPTY_FILTERS)
            setApplied(EMPTY_FILTERS)
          }}
        >
          Reset
        </Button>
      </form>
      {capped && (
        <Note tone="neutral">
          Showing the newest {PURCHASE_LIMIT} matching purchases — narrow the date range to see
          older ones. The CSV holds every matching purchase.
        </Note>
      )}
      <IndexSection
        title="Purchases"
        actions={
          <Button asChild variant="outline" size="small">
            <a href={purchasesCsvUrl(applied)} download>
              Download CSV
            </a>
          </Button>
        }
        query={{
          data: purchases.data?.purchases,
          isPending: purchases.isPending,
          isError: purchases.isError,
          error: purchases.error,
        }}
        count={{ noun: 'purchase' }}
        body={{
          columns: PURCHASE_COLUMNS,
          rowKey: (p) => p.id,
          messages: {
            loading: 'Loading purchases…',
            empty: 'No purchases match these filters.',
            failed: purchases.error
              ? 'Failed to load purchases: ' + errorText(purchases.error)
              : undefined,
          },
        }}
      />
    </div>
  )
}
