import { FactList, type Fact } from '../../../patterns'
import type { ReconciliationPeriod } from '../api/reconciliation'
import { money, utcText } from '../ui'

function asOfValue(usd: string, asOf: string | null): Fact['value'] {
  return (
    <span className="tw:flex tw:flex-wrap tw:gap-x-2">
      <span>{money(usd)}</span>
      <span>{asOf ? `as of ${asOf}` : 'as of an unknown time'}</span>
    </span>
  )
}

export function DateBridge({ period }: { period: ReconciliationPeriod }) {
  const b = period.bridge
  const asOf = utcText(period.as_of)
  const facts: Fact[] = [
    {
      label: 'Reserved in this period and settled in it',
      value: money(b.reserved_in_period_settled_usd),
    },
    {
      label: 'Plus: reserved earlier, settled in this period',
      value: money(b.reserved_before_settled_in_usd),
    },
    { label: 'Settled in this period, by chain date', value: money(b.settled_in_period_usd) },
    {
      label: 'Reserved in this period, settled after it',
      value: asOfValue(b.reserved_in_settled_after_usd, asOf),
    },
    {
      label: 'Reserved in this period, still pending',
      value: asOfValue(b.reserved_in_still_pending_usd, asOf),
    },
  ]
  return (
    <section aria-label="Purchase date vs chain date" className="tw:flex tw:flex-col tw:gap-3">
      <p className="tw:m-0">
        Spending limits and the Overview count a purchase on the day it was reserved. Cash counts it
        on the day the chain settled it, which can be later. The first two lines add up to what
        settled in this period by chain date; the last two are purchases reserved in this period
        whose money moved after it, or has not moved yet.
      </p>
      <FactList facts={facts} />
    </section>
  )
}
