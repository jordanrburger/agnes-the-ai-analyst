import { Badge, Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { ApiError } from '../../../api/errors'
import { FactList, type DetailSection, type QueryLike } from '../../../patterns'
import { mandatesApi, type FinanceMandate } from '../api/mandates'
import { MANDATE_STATUS_TEXT, windowBounds } from '../mandates/columns'
import { limitRows } from '../mandates/LimitsPopover'
import { RevokeMandate } from '../mandates/MandatesPanel'
import { PAYMENT_WINDOW_EXPLAINED, paymentWindowText } from '../mandates/PaymentWindow'
import { validId } from '../purchases/search'
import { MUTED } from '../shell/StatusBadge'
import { useWalletApi } from '../shell/useWalletOverview'
import { AgentName, CopyButton, PersonName, agentLabel, money, personLabel, utcText } from '../ui'
import { mandateDetailApi, mandateDetailKeys } from './api'
import { RecordPurchases } from './RecordPurchases'

export const MANDATE_NOT_FOUND = 'This Spending Mandate does not exist'

const NOT_FOUND = new ApiError(MANDATE_NOT_FOUND, 404)

const STATUS_COLOR = {
  active: 'green-inverse',
  revoked: 'red',
  expired: 'gray-inverse',
} as const

export function useMandateRecord(mandateId: string): QueryLike<FinanceMandate> {
  const api = useWalletApi()
  const valid = validId(mandateId) !== undefined
  const query = useQuery({
    queryKey: mandateDetailKeys.get(mandateId),
    queryFn: () => mandateDetailApi(api).get(mandateId),
    enabled: valid,
  })
  if (!valid) return { data: undefined, isPending: false, isError: true, error: NOT_FOUND }
  return query
}

export function mandateTitle(mandate: FinanceMandate): string {
  return `${agentLabel(mandate.agent)} for ${personLabel(mandate.funding_user)}`
}

function windowText(mandate: FinanceMandate) {
  if (mandate.usage_window.kind === 'lifetime')
    return (
      <span className="tw:flex tw:flex-col">
        <span>Lifetime</span>
        <span className={MUTED}>Since the mandate was created</span>
      </span>
    )
  const bounds = windowBounds(mandate)
  return (
    <span className="tw:flex tw:flex-col">
      <span>This month</span>
      {bounds && <span className={MUTED}>{bounds}</span>}
    </span>
  )
}

function remainingText(mandate: FinanceMandate): string {
  if (mandate.mandate_remaining_usd !== null) return money(mandate.mandate_remaining_usd)
  return mandate.status === 'expired' ? 'None, the mandate expired' : 'None, the mandate is revoked'
}

function PaymentWindowFact({ mandate }: { mandate: FinanceMandate }) {
  const text = paymentWindowText(mandate)
  if (text === null) return <span>Unknown</span>
  return (
    <span className="tw:flex tw:flex-col">
      <span>{`For newly signed payments: ${text}`}</span>
      {typeof mandate.authorization_ceiling_seconds === 'number' && (
        <span className={MUTED}>{PAYMENT_WINDOW_EXPLAINED}</span>
      )}
    </span>
  )
}

function UsageBody({ mandate }: { mandate: FinanceMandate }) {
  return (
    <FactList
      facts={[
        { label: 'Amount', value: money(mandate.amount_usd) },
        {
          label: 'Cap per purchase',
          value:
            mandate.per_purchase_cap_usd === null ? 'None' : money(mandate.per_purchase_cap_usd),
        },
        { label: 'Usage window', value: windowText(mandate) },
        { label: 'Settled', value: money(mandate.settled_usd) },
        { label: 'Pending', value: money(mandate.pending_usd) },
        { label: 'Mandate remaining', value: remainingText(mandate) },
        { label: 'Payment window', value: <PaymentWindowFact mandate={mandate} /> },
      ]}
    />
  )
}

function LimitsBody({ mandate }: { mandate: FinanceMandate }) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <p className={MUTED}>
        Mandate remaining is headroom on this mandate, not guaranteed spending power. A purchase
        must also fit every limit below.
      </p>
      <FactList
        facts={limitRows(mandate.effective_limits).map(([label, value]) => ({ label, value }))}
      />
    </div>
  )
}

function StatusFact({ mandate }: { mandate: FinanceMandate }) {
  return (
    <span className="tw:flex tw:flex-col tw:items-start tw:gap-1">
      <Badge color={STATUS_COLOR[mandate.status]}>{MANDATE_STATUS_TEXT[mandate.status]}</Badge>
      {mandate.status === 'revoked' && (
        <>
          <span className={MUTED}>
            By <PersonName person={mandate.revoked_by} />
            {mandate.revoked_at ? ` on ${utcText(mandate.revoked_at) ?? ''}` : ''}
          </span>
          <span className="tw:whitespace-pre-wrap tw:break-words">
            {mandate.revoke_reason || 'No reason recorded'}
          </span>
        </>
      )}
    </span>
  )
}

function MandateControls({ mandate }: { mandate: FinanceMandate }) {
  const api = useWalletApi()
  const client = useMemo(() => mandatesApi(api), [api])
  const [revoking, setRevoking] = useState(false)
  return (
    <>
      {mandate.status === 'active' ? (
        <>
          <p>Stop new purchases under this mandate. The agent keeps its other mandates.</p>
          <p className={MUTED}>
            Revoking also stops Agnes from sending a signed payment again. It does not recall a
            payment the merchant already received: that one can still be collected until its window
            ends.
          </p>
          <Button type="button" variant="danger" size="small" onClick={() => setRevoking(true)}>
            Revoke
          </Button>
        </>
      ) : (
        <p>{`This mandate is ${MANDATE_STATUS_TEXT[mandate.status].toLowerCase()}; no new purchase can be made under it.`}</p>
      )}
      {revoking && (
        <RevokeMandate client={client} mandate={mandate} onClose={() => setRevoking(false)} />
      )}
    </>
  )
}

export function mandateSections(mandate: FinanceMandate): DetailSection[] {
  return [
    {
      id: 'task',
      title: 'Task',
      body: (
        <div className="tw:flex tw:flex-col tw:gap-1">
          <p className="tw:whitespace-pre-wrap tw:break-words">{mandate.task}</p>
          <span className={`${MUTED} tw:text-sm`}>Stated by the agent</span>
        </div>
      ),
    },
    { id: 'usage', title: 'Usage', body: <UsageBody mandate={mandate} /> },
    { id: 'limits', title: 'Also limited by', body: <LimitsBody mandate={mandate} /> },
    { id: 'purchases', title: 'Purchases', body: <RecordPurchases by="mandate" id={mandate.id} /> },
  ]
}

export function mandateAside(canControl: boolean) {
  return (mandate: FinanceMandate): DetailSection[] => {
    const sections: DetailSection[] = [
      {
        id: 'facts',
        title: 'Spending Mandate',
        body: (
          <FactList
            facts={[
              { label: 'Funding User', value: <PersonName person={mandate.funding_user} /> },
              { label: 'Agent', value: <AgentName agent={mandate.agent} /> },
              { label: 'Status', value: <StatusFact mandate={mandate} /> },
              { label: 'Created', value: utcText(mandate.created_at) ?? 'Time not recorded' },
              { label: 'Expires', value: utcText(mandate.expires_at) ?? 'Unknown' },
              {
                label: 'Mandate ID',
                value: (
                  <span className="tw:inline-flex tw:items-center tw:gap-2">
                    <code>{mandate.id}</code>
                    <CopyButton value={mandate.id} label={`Copy mandate ID ${mandate.id}`} />
                  </span>
                ),
              },
            ]}
          />
        ),
      },
    ]
    if (canControl)
      sections.push({
        id: 'controls',
        title: 'Containment',
        body: <MandateControls mandate={mandate} />,
      })
    return sections
  }
}
