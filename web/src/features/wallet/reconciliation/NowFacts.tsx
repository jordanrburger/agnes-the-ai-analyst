import { FactList, type Fact } from '../../../patterns'
import type { ReconciliationNow } from '../api/reconciliation'
import { AsOf, money, utcText } from '../ui'
import { STATUS_TEXT, amountOrUnknown, countText, reasonText, unknownText } from './text'

function chainFact(now: ReconciliationNow): Fact {
  const observed = now.chain_observed_at ? utcText(now.chain_observed_at) : null
  if (now.chain_balance_usd === null)
    return { label: 'Chain balance', value: unknownText(now.chain_error), tone: 'warn' }
  return {
    label: 'Chain balance',
    value: (
      <span className="tw:flex tw:flex-wrap tw:gap-x-2">
        <span>{money(now.chain_balance_usd)}</span>
        <span>{observed ? `Read from the chain ${observed}` : 'Read time unknown'}</span>
      </span>
    ),
  }
}

function differenceReason(now: ReconciliationNow): string | null {
  if (now.chain_balance_usd === null) return now.chain_error ?? 'chain_unavailable'
  if (now.ledger_balance_usd === null) return now.ledger_unknown_reason ?? 'no_journal_entries'
  return null
}

function differenceFact(now: ReconciliationNow): Fact {
  if (now.unexplained_difference_usd === null)
    return {
      label: 'Unexplained difference',
      value: unknownText(differenceReason(now)),
      tone: 'warn',
    }
  return {
    label: 'Unexplained difference',
    value: money(now.unexplained_difference_usd),
    tone: Number(now.unexplained_difference_usd) === 0 ? undefined : 'warn',
  }
}

function reconciliationFact(now: ReconciliationNow): Fact {
  const checked = now.scan_checked_at ? utcText(now.scan_checked_at) : null
  const block =
    now.reconciled_through_block === null
      ? 'No block reconciled yet'
      : `Reconciled through block ${now.reconciled_through_block}`
  const parts = [
    STATUS_TEXT[now.reconciliation_status],
    block,
    checked ? `last checked ${checked}` : 'not checked yet',
  ]
  if (now.reconciliation_status === 'halted' && now.halted_reason)
    parts.push(`reason: ${reasonText(now.halted_reason)}`)
  return {
    label: 'Wallet Reconciliation',
    value: parts.join(', '),
    tone: now.reconciliation_status === 'current' ? undefined : 'warn',
  }
}

export function NowFacts({ now }: { now: ReconciliationNow }) {
  const facts: Fact[] = [
    {
      label: 'Ledger balance',
      value: amountOrUnknown(now.ledger_balance_usd, now.ledger_unknown_reason),
      tone: now.ledger_balance_usd === null ? 'warn' : undefined,
    },
    {
      label: 'Pending Purchases',
      value: `${money(now.pending_usd)} · ${countText(now.pending_count, 'purchase')}`,
    },
    {
      label: 'Signed, not settled',
      value: `of which ${money(now.signed_pending_usd)} · ${countText(now.signed_count, 'purchase')}`,
    },
    {
      label: 'Available to spend',
      value: amountOrUnknown(now.available_usd, now.ledger_unknown_reason),
      tone: now.available_usd === null ? 'warn' : undefined,
    },
    chainFact(now),
    differenceFact(now),
    reconciliationFact(now),
  ]
  return (
    <section aria-label="Now" className="tw:flex tw:flex-col tw:gap-3">
      <p className="tw:m-0">
        Current figures, not part of the period above. Unexplained difference is the chain balance
        minus the ledger balance: zero means every movement the chain shows is in the ledger.
        Anything else means money moved that Agnes has not explained yet.
      </p>
      <AsOf at={now.as_of} />
      <FactList facts={facts} />
    </section>
  )
}
