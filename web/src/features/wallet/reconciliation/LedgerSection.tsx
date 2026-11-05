import { AppLink } from '../../../patterns/AppLink'
import { Button, Select, type SelectItem } from '@keboola/design'
import { useInfiniteQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import { IndexBody, type Column } from '../../../patterns'
import { SectionCard } from '../../../patterns/SectionCard'
import {
  ledgerCsvUrl,
  reconciliationApi,
  reconciliationKeys,
  type LedgerEntry,
  type LedgerKind,
  type PeriodBounds,
} from '../api/reconciliation'
import { errorText } from '../format'
import { SpaLink } from '../purchases/SpaLink'
import { useWalletApi } from '../shell/useWalletOverview'
import { AsOf, money, shortAddress, utcText } from '../ui'
import { LEDGER_KINDS } from './period'
import { KIND_TEXT, countText } from './text'

const ALL_KINDS = 'all'

const KIND_ITEMS: SelectItem[] = [
  { value: ALL_KINDS, label: 'All entries' },
  ...LEDGER_KINDS.map((k) => ({ value: k, label: KIND_TEXT[k] })),
]

const LEDGER_COLUMNS: Column<LedgerEntry>[] = [
  {
    id: 'occurred',
    header: 'Date',
    cell: (e) => (
      <span className="tw:flex tw:flex-col">
        <span>{utcText(e.occurred_at) ?? e.occurred_at}</span>
        {e.time_basis === 'recorded' && (
          <span className="tw:text-sm" style={{ color: 'var(--ds-warn-ink)' }}>
            Recording time, no chain date kept
          </span>
        )}
      </span>
    ),
  },
  { id: 'recorded', header: 'Recorded', cell: (e) => utcText(e.recorded_at) ?? e.recorded_at },
  { id: 'kind', header: 'Type', cell: (e) => KIND_TEXT[e.kind] },
  { id: 'amount', header: 'Amount', cell: (e) => money(e.amount_usd) },
  {
    id: 'purchase',
    header: 'Purchase',
    cell: (e) =>
      e.purchase_id ? (
        <SpaLink href={`/wallet/purchases/${encodeURIComponent(e.purchase_id)}`}>
          {e.purchase_id}
        </SpaLink>
      ) : (
        ''
      ),
  },
  {
    id: 'tx',
    header: 'Transaction',
    cell: (e) => {
      if (!e.tx_hash) return 'None'
      if (!e.explorer_url) return shortAddress(e.tx_hash)
      return (
        <AppLink href={e.explorer_url} target="_blank" rel="noreferrer">
          {shortAddress(e.tx_hash)}
        </AppLink>
      )
    },
  },
]

export interface LedgerSectionProps {
  period: PeriodBounds
  kind?: LedgerKind
  onKind: (kind?: LedgerKind) => void
}

export function LedgerSection({ period, kind, onKind }: LedgerSectionProps) {
  const api = useWalletApi()
  const client = useMemo(() => reconciliationApi(api), [api])
  const ledger = useInfiniteQuery({
    queryKey: reconciliationKeys.ledger(period, kind),
    queryFn: ({ pageParam }) => client.ledger(period, kind, pageParam),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => (last.last_page ? undefined : (last.next_cursor ?? undefined)),
  })
  const pages = ledger.data?.pages
  const first = pages?.[0]
  const last = pages?.[pages.length - 1]
  const rows = pages?.flatMap((p) => p.entries)
  const failed = ledger.isError && !ledger.isFetchNextPageError

  return (
    <SectionCard
      id="ledger"
      title="Ledger"
      meta={first && <AsOf at={first.as_of} timezone={first.timezone} />}
      actions={
        <Button asChild variant="secondary" size="small">
          <AppLink href={ledgerCsvUrl(period, kind)} download>
            Download ledger CSV
          </AppLink>
        </Button>
      }
    >
      <section aria-label="Ledger entries" className="tw:flex tw:flex-col tw:gap-3">
        <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-3">
          <Select
            id="wallet-ledger-kind"
            aria-label="Entry type"
            items={KIND_ITEMS}
            value={kind ?? ALL_KINDS}
            onValueChange={(value) => onKind(LEDGER_KINDS.find((k) => k === value))}
          />
          {first && <span>{`${countText(first.total, 'entry', 'entries')} in this period`}</span>}
        </div>
        <IndexBody<LedgerEntry>
          columns={LEDGER_COLUMNS}
          rows={rows}
          rowKey={(e) => e.id}
          state={ledger.isPending ? 'loading' : failed ? 'failed' : 'ready'}
          tableClassName="ds-table"
          messages={{
            loading: 'Loading ledger…',
            empty: 'No ledger entries in this period.',
            failed: ledger.error
              ? 'Failed to load the ledger: ' + errorText(ledger.error)
              : undefined,
          }}
          footer={
            last && (
              <div className="tw:flex tw:items-center tw:gap-3 tw:pt-3">
                {ledger.hasNextPage ? (
                  <Button
                    variant="secondary"
                    size="small"
                    disabled={ledger.isFetchingNextPage}
                    onClick={() => void ledger.fetchNextPage()}
                  >
                    Load more
                  </Button>
                ) : (
                  <>
                    <span>All loaded</span>
                    <span>
                      This list is a live view and may miss an entry recorded later with an earlier
                      chain date; the CSV export is the complete record.
                    </span>
                  </>
                )}
                {ledger.isFetchNextPageError && (
                  <span role="alert">
                    {'Failed to load more entries: ' + errorText(ledger.error)}
                  </span>
                )}
              </div>
            )
          }
        />
      </section>
    </SectionCard>
  )
}
