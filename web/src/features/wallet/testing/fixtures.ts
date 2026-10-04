export const ADDRESS = '0x00000000000000000000000000000000000000a1'
export const TX = '0x' + 'b'.repeat(64)

export const OVERVIEW = {
  address: ADDRESS,
  network: 'base-sepolia',
  status: 'active',
  balance_usd: '125.50',
  balance_error: null,
  outstanding_usd: '3.00',
  settled_today_usd: '1.25',
  settled_month_usd: '40.00',
  signed_count: 2,
  scan_cursor_block: 123456,
  scan_halted_reason: null,
}

export const PURCHASE = {
  id: 'p1',
  reserved_at: '2026-10-02T10:00:00Z',
  funding_user_id: 'user-ada',
  agent_id: 'agent-research',
  session_id: null,
  turn_id: null,
  mandate_id: 'm1',
  merchant_id: 'mer1',
  merchant_origin: 'https://api.example.com',
  url: 'https://api.example.com/report',
  purpose: 'report',
  amount_usd: '0.50',
  state: 'settled',
  refusal: null,
  tx_hash: TX,
  response_status: 200,
  network: 'base',
}

export const MERCHANT = {
  id: 'mer1',
  origin: 'https://api.example.com',
  pay_to: '0x00000000000000000000000000000000000000c3',
  network: 'base-sepolia',
  display_name: 'Example API',
  status: 'observed',
  status_reason: null,
  daily_usd: null,
  monthly_usd: null,
  published_max_usd: '1.00',
  first_seen_agent_id: 'agent-research',
  created_at: '2026-10-01T00:00:00Z',
  updated_at: '2026-10-01T00:00:00Z',
}

export const ALLOWANCE = {
  user_id: 'user-ada',
  email: 'ada@example.com',
  name: 'Ada Lovelace',
  daily_usd: '5.00',
  monthly_usd: '50.00',
  frozen: false,
  set_by: 'admin-1',
  updated_at: '2026-10-01T00:00:00Z',
}

export const NOTICES = {
  notices: [
    {
      id: 'n1',
      kind: 'low_balance',
      title: 'Older notice',
      message: 'Balance dropped.',
      created_at: '2026-10-01T08:00:00Z',
      delivered_at: null,
    },
    {
      id: 'n2',
      kind: 'scan_halted',
      title: 'Newer notice',
      message: 'Reconciliation halted.',
      created_at: '2026-10-02T08:00:00Z',
      delivered_at: '2026-10-02T08:01:00Z',
    },
  ],
}

export const WALLET_STATE = {
  id: 'w1',
  address: ADDRESS,
  network: 'base-sepolia',
  status: 'active',
}
