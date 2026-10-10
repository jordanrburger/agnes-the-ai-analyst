import { Badge } from '@keboola/design'
import type { ComponentProps } from 'react'
import type { Column } from '../../../patterns'
import type { FinanceAccess } from '../api/access'
import { SpaLink } from '../purchases/SpaLink'
import { AgentName, AsOf, PersonName, money, utcText } from '../ui'
import {
  OUTCOME_TEXT,
  STATUS_LABEL,
  STATUS_TEXT,
  balanceFacts,
  buyingAgent,
  callsFailed,
  fundingPerson,
  managerDiffersFromPayer,
  managingPerson,
  sharingText,
  type AccessStatus,
} from './model'

const MUTED = 'tw:text-muted-foreground'
const STACK = 'tw:flex tw:flex-col tw:gap-1'

type BadgeColor = ComponentProps<typeof Badge>['color']

const STATUS_COLOR: Record<AccessStatus, BadgeColor> = {
  provisioning: 'amber-inverse',
  active: 'green-inverse',
  provisioning_failed: 'red',
  failed: 'red',
  expired: 'gray-inverse',
  revoked: 'red',
}

function Status({ a }: { a: FinanceAccess }) {
  return (
    <div className={STACK}>
      <span>
        <Badge color={STATUS_COLOR[a.status]}>{STATUS_LABEL[a.status]}</Badge>
      </span>
      <span className={MUTED}>{STATUS_TEXT[a.status]}</span>
      {a.revoked_at && <span className={MUTED}>Revoked {utcText(a.revoked_at)}</span>}
      {a.revoked_reason && <span className={MUTED}>Reason: {a.revoked_reason}</span>}
    </div>
  )
}

function Balance({ a }: { a: FinanceAccess }) {
  const facts = balanceFacts(a)
  return (
    <div className={STACK}>
      <span>{facts.text}</span>
      {facts.observedAt && <AsOf at={facts.observedAt} />}
    </div>
  )
}

function Sharing({ a }: { a: FinanceAccess }) {
  return (
    <div className={STACK}>
      <span>{sharingText(a)}</span>
      {a.sharing.locked && (
        <span title="Finance locked the sharing; it can only be narrowed until unlocked.">
          <Badge color="blue-inverse">Locked</Badge>
        </span>
      )}
    </div>
  )
}

function Generations({ a }: { a: FinanceAccess }) {
  if (a.generations.length === 0) return <span className={MUTED}>No purchase recorded</span>
  return (
    <ul className="tw:m-0 tw:list-none tw:p-0">
      {a.generations.map((g) => {
        const label = `#${g.generation} ${OUTCOME_TEXT[g.outcome]} (${money(g.amount_usd)})`
        return (
          <li key={g.generation}>
            {g.purchase_id ? (
              <SpaLink href={`/wallet/purchases/${encodeURIComponent(g.purchase_id)}`}>
                {label}
              </SpaLink>
            ) : (
              label
            )}
          </li>
        )
      })}
    </ul>
  )
}

function Calls({ a }: { a: FinanceAccess }) {
  const u = a.usage
  return (
    <div className={STACK}>
      <span>{u.total === 1 ? '1 call' : `${u.total} calls`}</span>
      {u.total > 0 && (
        <span className={MUTED}>
          {u.ok} succeeded, {callsFailed(u)} did not
          {u.started > 0 ? `, ${u.started} still running` : ''}
        </span>
      )}
    </div>
  )
}

export const ACCESS_COLUMNS: Column<FinanceAccess>[] = [
  { id: 'merchant', header: 'Merchant', cell: (a) => a.merchant_name },
  { id: 'agent', header: 'Bought by', cell: (a) => <AgentName agent={buyingAgent(a)} /> },
  {
    id: 'funder',
    header: 'Paid from the allowance of',
    cell: (a) => <PersonName person={fundingPerson(a)} detail />,
  },
  {
    id: 'manager',
    header: 'Managed by',
    cell: (a) =>
      managerDiffersFromPayer(a) ? (
        <PersonName person={managingPerson(a)} detail />
      ) : (
        <span className={MUTED}>Same as the payer</span>
      ),
  },
  { id: 'status', header: 'Status', cell: (a) => <Status a={a} /> },
  {
    id: 'expires',
    header: 'Expires',
    cell: (a) =>
      a.expires_at ? utcText(a.expires_at) : <span className={MUTED}>No expiry recorded</span>,
  },
  { id: 'balance', header: 'Balance at the merchant', cell: (a) => <Balance a={a} /> },
  { id: 'sharing', header: 'Who may call', cell: (a) => <Sharing a={a} /> },
  { id: 'generations', header: 'Purchases', cell: (a) => <Generations a={a} /> },
  { id: 'calls', header: 'Calls', cell: (a) => <Calls a={a} /> },
]
