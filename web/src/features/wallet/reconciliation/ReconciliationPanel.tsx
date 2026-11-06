import { AppLink } from '../../../patterns/AppLink'
import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import { StateView } from '../../../patterns'
import { SectionCard } from '../../../patterns/SectionCard'
import {
  reconciliationApi,
  reconciliationKeys,
  type LedgerKind,
  type PeriodBounds,
} from '../api/reconciliation'
import { errorText, isNotFound } from '../format'
import { useWalletApi } from '../shell/useWalletOverview'
import { DateBridge } from './DateBridge'
import { LedgerSection } from './LedgerSection'
import { NowFacts } from './NowFacts'
import { dayBefore } from './period'
import { PeriodPicker } from './PeriodPicker'
import { PeriodStatement } from './PeriodStatement'

export interface ReconciliationPanelProps {
  period: PeriodBounds
  kind?: LedgerKind
  onPeriod: (period: PeriodBounds) => void
  onKind: (kind?: LedgerKind) => void
}

function purchasesHref(period: PeriodBounds): string {
  return `/wallet/purchases?${new URLSearchParams({ since: period.since, until: dayBefore(period.until) }).toString()}`
}

export function ReconciliationPanel({ period, kind, onPeriod, onKind }: ReconciliationPanelProps) {
  const api = useWalletApi()
  const client = useMemo(() => reconciliationApi(api), [api])
  const report = useQuery({
    queryKey: reconciliationKeys.get(period),
    queryFn: () => client.get(period),
  })

  const picker = (
    <PeriodPicker key={`${period.since}/${period.until}`} period={period} onChange={onPeriod} />
  )

  if (!report.data) {
    const state = report.isPending ? (
      <StateView state="loading" message="Loading reconciliation…" />
    ) : isNotFound(report.error) ? (
      <StateView state="empty" message="No Agent Wallet is provisioned on this instance." />
    ) : (
      <StateView
        state="failed"
        message={'Failed to load the reconciliation: ' + errorText(report.error)}
      />
    )
    return (
      <div className="tw:flex tw:flex-col tw:gap-4">
        {picker}
        {state}
      </div>
    )
  }

  const { period: statement, current } = report.data
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      {picker}
      <SectionCard
        id="statement"
        title="Period statement"
        actions={
          <AppLink href={purchasesHref(period)}>View purchases reserved in this period</AppLink>
        }
      >
        <PeriodStatement period={statement} bounds={period} />
      </SectionCard>
      <SectionCard id="now" title="Now">
        <NowFacts now={current} />
      </SectionCard>
      <SectionCard id="bridge" title="Purchase date vs chain date">
        <DateBridge period={statement} />
      </SectionCard>
      <LedgerSection period={period} kind={kind} onKind={onKind} />
    </div>
  )
}
