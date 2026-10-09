import type { AccessView, FinanceAccess, FinanceAccessList } from '../api/access'
import { money, utcText, type AgentRef, type ControlState, type PersonRef } from '../ui'

export type AccessStatus = FinanceAccess['status']
export type Generation = FinanceAccess['generations'][number]

export const STATUS_LABEL: Record<AccessStatus, string> = {
  provisioning: 'Setting up',
  active: 'Active',
  provisioning_failed: 'Setup failed',
  failed: 'Failed',
  expired: 'Expired',
  revoked: 'Revoked',
}

export const STATUS_TEXT: Record<AccessStatus, string> = {
  provisioning: 'Paid for; the merchant is still setting it up.',
  active: 'Ready to call.',
  provisioning_failed:
    'Paid for, but setup failed at the merchant. Reprovision retries it without paying again.',
  failed: 'The purchase did not complete; nothing usable was bought.',
  expired: 'Past its lifetime; every call is refused.',
  revoked: 'Revoked by finance; every call is refused for good.',
}

export const OUTCOME_TEXT: Record<Generation['outcome'], string> = {
  active: 'In use',
  pending: 'Being set up',
  superseded: 'Replaced by a newer one',
  failed_unpaid: 'Failed before payment',
  failed_paid: 'Paid, but setup failed',
  paid_lost_activation: 'Paid, but a newer one became active first',
}

export function mergeAccessPages(pages: FinanceAccessList[]): FinanceAccess[] {
  const byId = new Map<string, FinanceAccess>()
  for (const page of pages) for (const row of page.accesses) byId.set(row.access_id, row)
  return [...byId.values()]
}

export function accessName(a: Pick<FinanceAccess, 'merchant_name'>): string {
  return `${a.merchant_name} access`
}

export function buyingAgent(a: FinanceAccess): AgentRef {
  return {
    id: a.buying_agent_id,
    name: a.buying_agent_name,
    deleted: a.buying_agent_name === null,
  }
}

export function fundingPerson(a: FinanceAccess): PersonRef {
  return {
    id: a.funding_user_id,
    name: a.funding_user_name,
    email: a.funding_user_email,
    deleted: a.funding_user_name === null && a.funding_user_email === null,
  }
}

export function managingPerson(a: FinanceAccess): PersonRef {
  return {
    id: a.manager_user_id,
    name: a.manager_user_name,
    email: a.manager_user_email,
    deleted: a.manager_user_name === null && a.manager_user_email === null,
  }
}

export function managerDiffersFromPayer(a: FinanceAccess): boolean {
  return a.manager_user_id !== a.funding_user_id
}

function groupName(names: Record<string, string>, id: string): string {
  return names[id] ?? `a deleted group (${id})`
}

export function sharingSummary(
  sharing: AccessView['sharing'],
  names: Record<string, string>,
): string {
  if (sharing.everyone) return 'Everyone'
  if (sharing.group_ids.length === 0) return 'Only the buying agent'
  return `Groups: ${sharing.group_ids.map((id) => groupName(names, id)).join(', ')}`
}

export function sharingText(a: FinanceAccess): string {
  return sharingSummary(a.sharing, a.group_names)
}

export function sharingChoices(a: FinanceAccess): { value: string; label: string }[] {
  return [
    ...(a.sharing.everyone ? [{ value: 'everyone', label: 'Everyone' }] : []),
    ...a.sharing.group_ids.map((id) => ({
      value: `group:${id}`,
      label: groupName(a.group_names, id),
    })),
  ]
}

export interface BalanceFacts {
  text: string
  observedAt: string | null
}

type BalanceSource = Pick<
  AccessView,
  'status' | 'balance_status' | 'balance_usd' | 'balance_observed_at'
>

function unknownReason(a: BalanceSource): string {
  if (a.status !== 'active' && a.status !== 'provisioning')
    return 'no active credential at the merchant'
  if (a.balance_observed_at === null) return 'not read from the merchant yet'
  return 'the last read at the merchant failed'
}

export function balanceFacts(a: BalanceSource): BalanceFacts {
  if (a.balance_status === 'ok' && a.balance_usd !== null)
    return { text: money(a.balance_usd), observedAt: a.balance_observed_at }
  return { text: `Unknown (${unknownReason(a)})`, observedAt: a.balance_observed_at }
}

export function callsFailed(u: FinanceAccess['usage']): number {
  return u.denied + u.upstream_error + u.timeout + u.cancelled + u.unknown
}

export function accessControlState(
  a: AccessView,
  groupNames: Record<string, string>,
): ControlState {
  return {
    status: STATUS_LABEL[a.status],
    who_may_call: sharingSummary(a.sharing, groupNames),
    sharing_locked: a.sharing.locked ? 'Yes' : 'No',
    expires: a.expires_at ? utcText(a.expires_at) : null,
    prepaid_credit: balanceFacts(a).text,
  }
}
