import { Link } from '@tanstack/react-router'
import { IndexBody, Note, type Column } from '../../../patterns'
import type { LedgerKind, PeriodBounds, ReconciliationPeriod } from '../api/reconciliation'
import { AsOf, money } from '../ui'
import { completenessText, periodText } from './period'
import { countText } from './text'
import { useBrand } from '../../../brand'

interface StatementLine {
  key: string
  label: string
  amount: string
  unknown?: boolean
  entries?: string
  drill?: { kind: LedgerKind; label: string }
}

const NO_ENTRIES = 'no_journal_entries_before_bound'

const NO_ENTRIES_TEXT = {
  opening: 'The wallet had no entries before this period',
  closing: 'The wallet had no entries by the end of this period',
}

function boundText(
  usd: string | null,
  reason: string | null | undefined,
  side: 'opening' | 'closing',
): string {
  if (usd !== null) return money(usd)
  if (reason === NO_ENTRIES) return NO_ENTRIES_TEXT[side]
  if (!reason) return 'Unknown'
  return `Unknown (${reason.replace(/_/g, ' ')})`
}

function unknownBound(usd: string | null, reason: string | null | undefined): boolean {
  return usd === null && reason !== NO_ENTRIES
}

function statementLines(period: ReconciliationPeriod): StatementLine[] {
  return [
    {
      key: 'opening',
      label: 'Opening ledger balance',
      amount: boundText(period.opening_usd, period.opening_unknown_reason, 'opening'),
      unknown: unknownBound(period.opening_usd, period.opening_unknown_reason),
    },
    {
      key: 'deposits',
      label: '+ Deposits',
      amount: money(period.deposits_usd),
      entries: countText(period.deposit_count, 'deposit'),
      drill: { kind: 'topup', label: 'View deposits' },
    },
    {
      key: 'settled',
      label: '− Settled outflows',
      amount: money(period.settled_outflows_usd),
      entries: countText(period.settled_count, 'settlement'),
      drill: { kind: 'purchase', label: 'View settlements' },
    },
    {
      key: 'unexplained',
      label: '− Unexplained outflows',
      amount: money(period.unexplained_outflows_usd),
      entries: countText(period.unexplained_count, 'outflow'),
      drill: { kind: 'outflow_unexplained', label: 'View unexplained outflows' },
    },
    {
      key: 'adjustments',
      label: '± Adjustments',
      amount: money(period.adjustments_usd),
    },
    {
      key: 'closing',
      label: period.complete ? 'Closing ledger balance' : 'Ledger balance to date',
      amount: boundText(period.closing_ledger_usd, period.closing_unknown_reason, 'closing'),
      unknown: unknownBound(period.closing_ledger_usd, period.closing_unknown_reason),
    },
  ]
}

function columns(bounds: PeriodBounds): Column<StatementLine>[] {
  return [
    { id: 'line', header: 'Line', cell: (l) => <strong>{l.label}</strong> },
    {
      id: 'amount',
      header: 'Amount',
      cell: (l) =>
        l.unknown ? <span style={{ color: 'var(--ds-warn-ink)' }}>{l.amount}</span> : l.amount,
    },
    { id: 'entries', header: 'Entries', cell: (l) => l.entries ?? '' },
    {
      id: 'drill',
      header: 'Ledger rows',
      cell: (l) =>
        l.drill ? (
          <Link
            to="/wallet/reconciliation"
            search={{ since: bounds.since, until: bounds.until, kind: l.drill.kind }}
            hash="ledger"
          >
            {l.drill.label}
          </Link>
        ) : (
          ''
        ),
    },
  ]
}

export interface PeriodStatementProps {
  period: ReconciliationPeriod
  bounds: PeriodBounds
}

export function PeriodStatement({ period, bounds }: PeriodStatementProps) {
  const brand = useBrand()
  return (
    <section aria-label="Period statement" className="tw:flex tw:flex-col tw:gap-3">
      <p className="tw:m-0">
        {`${periodText(bounds, period.complete)}. Dated by chain date: when the block that moved the money was mined. `}
        {period.opening_usd === null || period.closing_ledger_usd === null
          ? 'Deposits, settled and unexplained outflows and adjustments are listed, but there is no opening balance to check the totals against.'
          : 'Opening balance plus deposits, minus settled and unexplained outflows, plus or minus adjustments, gives the closing ledger balance.'}
      </p>
      <p className="tw:m-0">{completenessText(period)}</p>
      <AsOf at={period.as_of} timezone={period.timezone} />
      {period.recorded_basis_entries > 0 && (
        <Note tone="warn">
          {`${countText(period.recorded_basis_entries, 'entry in this period is', 'entries in this period are')} dated by when ${brand.full} recorded them, not by the chain: they were written before chain dates were kept. A recording time can be later than the chain event, so such an entry may fall in a later period than the money moved.`}
        </Note>
      )}
      <IndexBody<StatementLine>
        columns={columns(bounds)}
        rows={statementLines(period)}
        rowKey={(l) => l.key}
        state="ready"
        tableClassName="ds-table"
        messages={{ loading: null, empty: null }}
      />
    </section>
  )
}
