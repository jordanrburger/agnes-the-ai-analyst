import type { AccessView, FinanceAccess, FinanceAccessList } from '../api/access'

export const ACCESS_PATH = '/api/v1/wallet/finance/access'

export const ACCESS_USAGE = {
  key: 'acc1',
  total: 7,
  ok: 5,
  denied: 1,
  upstream_error: 1,
  timeout: 0,
  cancelled: 0,
  started: 0,
  unknown: 0,
} satisfies FinanceAccess['usage']

export const ACCESS = {
  access_id: 'acc1',
  adapter: 'apify',
  merchant_name: 'Apify',
  mcp_source_id: 'src1',
  status: 'active',
  expires_at: '2026-10-16T10:00:00Z',
  balance_usd: null,
  balance_status: 'unknown',
  balance_observed_at: null,
  sharing: { everyone: false, group_ids: ['grp-sales', 'grp-ops'], locked: true },
  group_names: { 'grp-sales': 'Sales', 'grp-ops': 'Operations' },
  buying_agent_id: 'agent-research',
  buying_agent_name: 'Research bot',
  funding_user_id: 'user-ada',
  funding_user_email: 'ada@example.com',
  funding_user_name: 'Ada Lovelace',
  manager_user_id: 'user-ada',
  manager_user_email: 'ada@example.com',
  manager_user_name: 'Ada Lovelace',
  purchase_id: 'p9',
  purchase_state: 'settled',
  tools: [],
  mutating_tools: [],
  is_manager: false,
  created_at: '2026-10-02T10:00:00Z',
  sharing_locked_by: 'admin-1',
  sharing_locked_at: '2026-10-03T10:00:00Z',
  revoked_by: null,
  revoked_at: null,
  revoked_reason: null,
  usage: ACCESS_USAGE,
  reprovisionable: false,
  generations: [
    {
      generation: 1,
      status: 'superseded',
      outcome: 'paid_lost_activation',
      payer_user_id: 'user-ada',
      spent_by_user_id: 'user-ada',
      amount_usd: '1.00',
      paid: true,
      purchase_id: 'p8',
      purchase_state: 'settled',
      created_at: '2026-10-02T10:00:00Z',
      activated_at: null,
      expires_at: null,
      failure_reason: null,
    },
    {
      generation: 2,
      status: 'active',
      outcome: 'active',
      payer_user_id: 'user-ada',
      spent_by_user_id: 'user-ada',
      amount_usd: '1.00',
      paid: true,
      purchase_id: 'p9',
      purchase_state: 'settled',
      created_at: '2026-10-02T11:00:00Z',
      activated_at: '2026-10-02T11:01:00Z',
      expires_at: '2026-10-16T10:00:00Z',
      failure_reason: null,
    },
  ],
} satisfies FinanceAccess

export function accessPage(
  accesses: FinanceAccess[],
  next_offset: number | null = null,
): FinanceAccessList {
  return { accesses, next_offset }
}

export function accessView(access: FinanceAccess, patch: Partial<AccessView> = {}): AccessView {
  return {
    access_id: access.access_id,
    mcp_source_id: access.mcp_source_id,
    adapter: access.adapter,
    status: access.status,
    expires_at: access.expires_at,
    balance_usd: access.balance_usd,
    balance_status: access.balance_status,
    balance_observed_at: access.balance_observed_at,
    sharing: access.sharing,
    buying_agent_id: access.buying_agent_id,
    funding_user_id: access.funding_user_id,
    manager_user_id: access.manager_user_id,
    purchase_id: access.purchase_id,
    purchase_state: access.purchase_state,
    tools: access.tools,
    mutating_tools: access.mutating_tools,
    is_manager: access.is_manager,
    ...patch,
  }
}
