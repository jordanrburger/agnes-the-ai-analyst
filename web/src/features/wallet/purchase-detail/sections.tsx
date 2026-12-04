import { AppLink } from '../../../patterns/AppLink'
import { FactList, type DetailSection, type Fact, type PageHeaderStatus } from '../../../patterns'
import { shortHash } from '../format'
import { SpaLink } from '../purchases/SpaLink'
import { networkLabel, txExplorerUrl } from '../shell/network'
import { walletStatus } from '../shell/StatusBadge'
import {
  AgentName,
  CopyButton,
  DELIVERY_OUTCOME_TEXT,
  PAYMENT_STATE_TEXT,
  PersonName,
  agentLabel,
  money,
  personLabel,
  stateText,
  utcText,
} from '../ui'
import type { PurchaseDetail, TimelineEvent } from './api'
import { currentBrand } from '../../../brand'

const EVENT_TEXT: Record<TimelineEvent['event'], string> = {
  reserved: 'Reserved',
  signed: 'Signed',
  sent: 'Sent to the Merchant',
  settled: 'Settled on chain',
  released: 'Released, nothing paid',
  refused: 'Refused',
}

const OUTCOME_EXPLANATION: Record<PurchaseDetail['delivery']['outcome'], string> = {
  response_received: 'The Merchant answered the request.',
  merchant_error: 'The Merchant answered with an error.',
  no_response: 'The request was sent and the Merchant never answered.',
  not_sent: 'The request was never sent to the Merchant.',
}

const TEXT = 'tw:whitespace-pre-wrap tw:break-words'

export function merchantName(purchase: PurchaseDetail): string | null {
  const merchant = purchase.merchant
  if (!merchant) return null
  return merchant.display_name || merchant.origin || merchant.id
}

export function purchaseTitle(purchase: PurchaseDetail): string {
  const merchant = merchantName(purchase)
  const amount = money(purchase.amount_usd)
  return merchant ? `${amount} to ${merchant}` : `${amount} purchase`
}

export function purchaseStatus(p: PurchaseDetail): PageHeaderStatus {
  return walletStatus(p.payment_state, stateText(PAYMENT_STATE_TEXT, p.payment_state))
}

export function purchaseSubtitle(p: PurchaseDetail): string {
  return `Made by ${agentLabel(p.agent)} for ${personLabel(p.funding_user)}`
}

function timeText(at: string | null | undefined): string {
  return (at && utcText(at)) || 'Time not recorded'
}

function plain(value: string | null | undefined, empty: string) {
  return value ? <span className={TEXT}>{value}</span> : empty
}

function whoSection(p: PurchaseDetail): DetailSection {
  const facts: Fact[] = [
    { label: 'Funding User', value: <PersonName person={p.funding_user} /> },
    { label: 'Agent', value: <AgentName agent={p.agent} /> },
    {
      label: 'Spending Mandate',
      value: (
        <SpaLink href={`/wallet/mandates?mandate=${encodeURIComponent(p.mandate_id)}`}>
          {p.mandate?.task || p.mandate_id}
        </SpaLink>
      ),
    },
    {
      label: 'Merchant',
      value: p.merchant ? (
        <span className="tw:flex tw:flex-col">
          <span className={TEXT}>{merchantName(p)}</span>
          {p.merchant.origin && p.merchant.origin !== merchantName(p) && (
            <span className={`${TEXT} tw:text-muted-foreground`}>{p.merchant.origin}</span>
          )}
        </span>
      ) : (
        'Unknown Merchant'
      ),
    },
    { label: 'URL', value: <span className="tw:break-all">{p.url}</span> },
  ]
  if (p.mandate) facts.splice(3, 0, { label: 'Mandate status', value: p.mandate.status })
  return { id: 'who', title: 'Who', body: <FactList facts={facts} /> }
}

function purposeSection(p: PurchaseDetail): DetailSection {
  return {
    id: 'purpose',
    title: 'Purpose',
    meta: `Stated by the agent. ${currentBrand().full} does not verify it.`,
    body: (
      <FactList
        facts={[
          { label: 'Purpose', value: plain(p.purpose, 'No purpose stated') },
          {
            label: 'Expected deliverable',
            value: plain(p.expected_deliverable, 'No deliverable stated'),
          },
        ]}
      />
    ),
  }
}

function timelineSection(p: PurchaseDetail): DetailSection {
  return {
    id: 'timeline',
    title: 'Timeline',
    meta: `Only events ${currentBrand().full} recorded are listed, in UTC.`,
    body: (
      <ol className="tw:m-0 tw:pl-5 tw:flex tw:flex-col tw:gap-2">
        {p.timeline.map((event, index) => (
          <li key={`${event.event}-${index}`}>
            <span className="tw:flex tw:flex-col">
              <strong>{EVENT_TEXT[event.event] ?? event.event}</strong>
              {event.at ? (
                <time dateTime={event.at}>{timeText(event.at)}</time>
              ) : (
                <span className="tw:text-muted-foreground">Time not recorded</span>
              )}
              {event.detail && <span className={TEXT}>{event.detail}</span>}
            </span>
          </li>
        ))}
      </ol>
    ),
  }
}

function noSettlementText(p: PurchaseDetail): string {
  if (p.payment_state === 'released' || p.payment_state === 'refused')
    return 'No settlement on chain. Nothing was paid.'
  return 'Not settled on chain yet.'
}

function settlementSection(p: PurchaseDetail): DetailSection {
  const s = p.settlement
  if (!s)
    return { id: 'settlement', title: 'Settlement evidence', body: <p>{noSettlementText(p)}</p> }
  const href = txExplorerUrl(p.network, s.tx_hash)
  return {
    id: 'settlement',
    title: 'Settlement evidence',
    body: (
      <FactList
        facts={[
          {
            label: 'Transaction',
            value: (
              <span className="tw:inline-flex tw:items-center tw:gap-2">
                {href ? (
                  <AppLink href={href} external>
                    {shortHash(s.tx_hash)}
                  </AppLink>
                ) : (
                  <span>{shortHash(s.tx_hash)}</span>
                )}
                <CopyButton value={s.tx_hash} label="Copy transaction hash" />
              </span>
            ),
          },
          { label: 'Network', value: networkLabel(p.network) },
          {
            label: 'Block',
            value: s.block_number === null ? 'Not recorded' : String(s.block_number),
          },
          {
            label: 'Block time',
            value: s.block_time ? timeText(s.block_time) : 'Not recorded',
          },
        ]}
      />
    ),
  }
}

function deliverySection(p: PurchaseDetail): DetailSection {
  const d = p.delivery
  return {
    id: 'delivery',
    title: 'Delivery Outcome',
    meta: 'Whether and how the Merchant answered. This is separate from the payment.',
    body: (
      <FactList
        facts={[
          {
            label: 'Outcome',
            value: (
              <span className="tw:flex tw:flex-col">
                <span>{stateText(DELIVERY_OUTCOME_TEXT, d.outcome)}</span>
                <span className="tw:text-muted-foreground">{OUTCOME_EXPLANATION[d.outcome]}</span>
              </span>
            ),
          },
          { label: 'Response body', value: d.body_retained ? 'Kept' : 'Not kept' },
          {
            label: 'Size',
            value: d.body_bytes === null ? 'Unknown' : `${d.body_bytes} bytes`,
          },
          { label: 'Truncated', value: d.truncated ? 'Yes' : 'No' },
        ]}
      />
    ),
  }
}

function technicalSection(p: PurchaseDetail): DetailSection {
  const t = p.technical
  const facts: Fact[] = [
    {
      label: 'HTTP status',
      value: p.delivery.response_status === null ? 'None' : String(p.delivery.response_status),
    },
    { label: 'Method', value: t.method },
    { label: 'Send attempts', value: String(t.send_attempts) },
    { label: 'Request SHA-256', value: <code className="tw:break-all">{t.request_sha256}</code> },
    {
      label: 'Response SHA-256',
      value: t.response_sha256 ? <code className="tw:break-all">{t.response_sha256}</code> : 'None',
    },
    { label: 'Nonce', value: t.nonce ? <code className="tw:break-all">{t.nonce}</code> : 'None' },
    { label: 'Valid before', value: t.valid_before ? timeText(t.valid_before) : 'None' },
    { label: 'Session', value: t.session_id ?? 'None' },
    { label: 'Turn', value: t.turn_id ?? 'None' },
    { label: 'Purchase ID', value: <code>{p.id}</code> },
  ]
  return {
    id: 'technical',
    title: 'Technical details',
    body: (
      <details>
        <summary>Show technical details</summary>
        <FactList facts={facts} />
      </details>
    ),
  }
}

export function mainSections(p: PurchaseDetail): DetailSection[] {
  return [
    whoSection(p),
    purposeSection(p),
    timelineSection(p),
    settlementSection(p),
    deliverySection(p),
    technicalSection(p),
  ]
}

export function summarySection(p: PurchaseDetail): DetailSection {
  const facts: Fact[] = [
    { label: 'Amount', value: money(p.amount_usd) },
    { label: 'Delivery Outcome', value: stateText(DELIVERY_OUTCOME_TEXT, p.delivery_outcome) },
    { label: 'Network', value: networkLabel(p.network) },
    { label: 'Reserved', value: timeText(p.reserved_at) },
    { label: 'Resolved', value: p.resolved_at ? timeText(p.resolved_at) : 'Not resolved yet' },
  ]
  if (p.refusal) facts.push({ label: 'Refusal', value: plain(p.refusal, '') })
  return { id: 'summary', title: 'Summary', body: <FactList facts={facts} /> }
}
