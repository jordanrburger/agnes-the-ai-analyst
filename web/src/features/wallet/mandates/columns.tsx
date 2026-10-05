import { Badge } from '@keboola/design'
import type { ComponentProps } from 'react'
import type { Column } from '../../../patterns'
import type { FinanceMandate, MandateStatus } from '../api/mandates'
import { AgentName, PersonName, RowMenu, copyText, money, utcText } from '../ui'
import { mandateHref } from '../detail/hrefs'
import { SpaLink } from '../purchases/SpaLink'
import { LimitsPopover } from './LimitsPopover'

const MUTED = 'tw:text-muted-foreground tw:text-sm'

export const MANDATE_STATUS_TEXT: Record<MandateStatus, string> = {
  active: 'Active',
  revoked: 'Revoked',
  expired: 'Expired',
}

const STATUS_COLOR: Record<MandateStatus, ComponentProps<typeof Badge>['color']> = {
  active: 'green-inverse',
  revoked: 'red',
  expired: 'gray-inverse',
}

function dayBefore(iso: string): string | null {
  const time = new Date(iso).getTime()
  if (Number.isNaN(time)) return null
  return new Date(time - 1).toISOString().slice(0, 10)
}

export function windowBounds(mandate: FinanceMandate): string | null {
  const { start, end } = mandate.usage_window
  if (!start || !end) return null
  const last = dayBefore(end)
  return last ? `${start.slice(0, 10)} – ${last} UTC` : null
}

function UsageWindow({ mandate }: { mandate: FinanceMandate }) {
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

function Remaining({ mandate }: { mandate: FinanceMandate }) {
  if (mandate.mandate_remaining_usd === null)
    return (
      <span className={MUTED}>
        {mandate.status === 'expired'
          ? 'None, the mandate expired'
          : 'None, the mandate is revoked'}
      </span>
    )
  return (
    <span className="tw:flex tw:flex-col tw:items-start">
      <span>{money(mandate.mandate_remaining_usd)}</span>
      <LimitsPopover task={mandate.task} limits={mandate.effective_limits} />
    </span>
  )
}

function Status({ mandate }: { mandate: FinanceMandate }) {
  return (
    <span className="tw:flex tw:flex-col tw:items-start tw:gap-1">
      <Badge color={STATUS_COLOR[mandate.status]}>{MANDATE_STATUS_TEXT[mandate.status]}</Badge>
      {mandate.status === 'revoked' && (
        <>
          <span className={MUTED}>
            By <PersonName person={mandate.revoked_by} />
            {mandate.revoked_at ? ` on ${utcText(mandate.revoked_at) ?? ''}` : ''}
          </span>
          {mandate.revoke_reason && (
            <span className="tw:whitespace-pre-wrap tw:break-words">{mandate.revoke_reason}</span>
          )}
        </>
      )}
    </span>
  )
}

export interface MandateColumnOptions {
  canControl: boolean
  onUser: (userId: string) => void
  onAgent: (agentId: string) => void
  onRevoke: (mandate: FinanceMandate) => void
}

export function mandateColumns({
  canControl,
  onUser,
  onAgent,
  onRevoke,
}: MandateColumnOptions): Column<FinanceMandate>[] {
  const columns: Column<FinanceMandate>[] = [
    {
      id: 'funding_user',
      header: 'Funding User',
      cell: (m) => <PersonName person={m.funding_user} detail />,
    },
    {
      id: 'agent',
      header: 'Agent',
      cell: (m) => <AgentName agent={m.agent} />,
    },
    {
      id: 'task',
      header: 'Task',
      cell: (m) => (
        <span className="tw:flex tw:flex-col" style={{ minWidth: '14rem' }}>
          <span className="tw:line-clamp-2 tw:break-words" title={m.task || m.id}>
            <SpaLink href={mandateHref(m.id)} title={m.task || m.id}>
              {m.task || m.id}
            </SpaLink>
          </span>
          <span className={MUTED}>Stated by the agent</span>
        </span>
      ),
    },
    {
      id: 'amount',
      header: 'Amount',
      cell: (m) => (
        <span className="tw:flex tw:flex-col">
          <span>{money(m.amount_usd)}</span>
          {m.per_purchase_cap_usd !== null && (
            <span className={MUTED}>up to {money(m.per_purchase_cap_usd)} per purchase</span>
          )}
        </span>
      ),
    },
    { id: 'window', header: 'Usage window', cell: (m) => <UsageWindow mandate={m} /> },
    { id: 'settled', header: 'Settled', cell: (m) => money(m.settled_usd) },
    { id: 'pending', header: 'Pending', cell: (m) => money(m.pending_usd) },
    { id: 'remaining', header: 'Mandate remaining', cell: (m) => <Remaining mandate={m} /> },
    { id: 'expires', header: 'Expires', cell: (m) => utcText(m.expires_at) ?? 'Unknown' },
    { id: 'status', header: 'Status', cell: (m) => <Status mandate={m} /> },
  ]
  columns.push({
    id: 'actions',
    header: <span className="tw:sr-only">Actions</span>,
    cell: (m) => {
      const task = m.task || m.id
      return (
        <RowMenu
          label={`Actions for mandate ${task}`}
          items={[
            ...(m.funding_user.deleted
              ? []
              : [
                  {
                    key: 'user',
                    label: 'Show only this person’s mandates',
                    onSelect: () => onUser(m.funding_user.id),
                  },
                ]),
            ...(m.agent.deleted
              ? []
              : [
                  {
                    key: 'agent',
                    label: 'Show only this agent’s mandates',
                    onSelect: () => onAgent(m.agent.id),
                  },
                ]),
            {
              key: 'copy',
              label: 'Copy mandate ID',
              onSelect: () => void copyText(m.id).catch(() => undefined),
            },
            ...(canControl && m.status === 'active'
              ? [{ key: 'revoke', label: 'Revoke', danger: true, onSelect: () => onRevoke(m) }]
              : []),
          ]}
        />
      )
    },
  })
  return columns
}
