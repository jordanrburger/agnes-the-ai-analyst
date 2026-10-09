import type { components } from '../../../api/schema'

type S = components['schemas']

export const ADDRESS = '0x00000000000000000000000000000000000000a1'
export const TX = '0x' + 'b'.repeat(64)
export const AS_OF = '2026-10-04T10:00:00Z'

export const ADA = {
  id: 'user-ada',
  name: 'Ada Lovelace',
  email: 'ada@example.com',
  deleted: false,
} satisfies S['PersonRef']

export const GRACE = {
  id: 'user-grace',
  name: 'Grace Hopper',
  email: 'grace@example.com',
  deleted: false,
} satisfies S['PersonRef']

export const DELETED_USER = {
  id: 'user-gone',
  name: null,
  email: null,
  deleted: true,
} satisfies S['PersonRef']

export const RESEARCH_AGENT = {
  id: 'agent-research',
  name: 'Research agent',
  deleted: false,
} satisfies S['AgentRef']

export const EXPOSURE = {
  scope: 'wallet',
  id: 'w1',
  reserved_usd: '0.75',
  signed_usd: '1.50',
  count: 3,
  as_of: AS_OF,
} satisfies S['ExposureView']

export const OVERVIEW_V2 = {
  address: ADDRESS,
  network: 'base-sepolia',
  funds: 'test',
  asset: 'USDC',
  chain_id: 84532,
  status: 'active',
  status_changed_by: null,
  status_changed_at: null,
  status_reason: null,
  current: {
    as_of: AS_OF,
    ledger_balance_usd: '122.50',
    ledger_unknown_reason: null,
    available_usd: '120.25',
    pending_usd: '2.25',
    pending_count: 3,
    signed_pending_usd: '1.50',
    signed_count: 2,
  },
  chain: { balance_usd: '125.50', error: null, observed_at: AS_OF },
  balance_check: {
    status: 'ok',
    shortfall_usd: null,
    block: 123460,
    observed_at: AS_OF,
    unknown_reason: null,
  },
  reconciliation: {
    status: 'current',
    checked_at: AS_OF,
    cursor_block: 123456,
    halted_reason: null,
    checked_through: AS_OF,
    failure: null,
    failure_detail: null,
    failed_at: null,
  },
  settled_today_usd: '1.25',
  settled_month_usd: '40.00',
  period_basis: 'reservation_date',
  timezone: 'UTC',
  last_deposit: { amount_usd: '100.00', at: '2026-10-01T12:00:00Z', tx_hash: TX },
  low_balance_threshold_usd: '10',
  action_items: [],
  action_truncated: false,
  activity_items: [],
  activity_truncated: false,
  can_control: true,
  can_manage_notices: true,
} satisfies S['WalletOverview']

export const OVERVIEW_READER = {
  ...OVERVIEW_V2,
  can_control: false,
  can_manage_notices: false,
} satisfies S['WalletOverview']

export const OVERVIEW_FROZEN = {
  ...OVERVIEW_V2,
  status: 'frozen',
  status_changed_by: ADA,
  status_changed_at: '2026-10-03T09:00:00Z',
  status_reason: 'Unknown merchant charged twice',
} satisfies S['WalletOverview']

export const OVERVIEW_HALTED = {
  ...OVERVIEW_V2,
  reconciliation: {
    status: 'halted',
    checked_at: '2026-10-04T09:00:00Z',
    cursor_block: 123400,
    halted_reason: 'rpc_mismatch',
    checked_through: '2026-10-04T08:59:00Z',
    failure: null,
    failure_detail: null,
    failed_at: null,
  },
  action_items: [
    {
      source: 'live',
      key: 'reconciliation_halted:wallet:w1',
      incident_key: 'reconciliation_halted:wallet:w1',
      kind: 'reconciliation_halted',
      severity: 'urgent',
      title: 'Reconciliation halted',
      detail: 'rpc_mismatch',
      since: '2026-10-04T09:00:00Z',
      entity_type: 'wallet',
      entity_id: 'w1',
      action_label: 'Resume reconciliation',
      action_href: '/wallet/settings#reconciliation',
    },
  ],
} satisfies S['WalletOverview']

export const BALANCE_SHORTFALL = {
  source: 'live',
  key: 'balance_shortfall:balance:base-sepolia:0xabc',
  incident_key: 'balance_shortfall:balance:base-sepolia:0xabc',
  kind: 'balance_shortfall',
  severity: 'urgent',
  title: '12.5 USD below the amount Agnes can account for',
  detail:
    'Ledger 122.5 USD, signed Wallet Purchases 1.5 USD, observed chain balance 108.5 USD at block 123460.',
  since: null,
  entity_type: 'wallet',
  entity_id: 'w1',
  action_label: 'Open reconciliation',
  action_href: '/wallet/reconciliation',
} satisfies S['LiveConditionView']

export const LOW_BALANCE = {
  source: 'live',
  key: 'low_balance:wallet:w1',
  incident_key: 'low_balance:wallet:w1',
  kind: 'low_balance',
  severity: 'warning',
  title: 'Agent Wallet balance is low',
  detail: 'Balance on chain is below $10.',
  since: null,
  entity_type: 'wallet',
  entity_id: 'w1',
  action_label: 'Fund the wallet',
  action_href: '/wallet/settings#funding',
} satisfies S['LiveConditionView']

export const OVERDUE_SETTLEMENT = {
  source: 'live',
  key: 'overdue_settlement:wallet:w1',
  incident_key: 'overdue_settlement:wallet:w1',
  kind: 'overdue_settlement',
  severity: 'urgent',
  title: '1.50 USD signed but not settled',
  detail: '2 signed purchases are older than 15 minutes.',
  since: '2026-10-04T09:30:00Z',
  entity_type: 'wallet',
  entity_id: 'w1',
  action_label: 'Review signed purchases',
  action_href: '/wallet/purchases?state=signed&sort=reserved_at&order=asc',
} satisfies S['LiveConditionView']

export const WALLET_STATE = {
  id: 'w1',
  address: ADDRESS,
  network: 'base-sepolia',
  status: 'active',
  status_changed_by: null,
  status_changed_at: null,
  status_reason: null,
  scan_halted_reason: null,
} satisfies S['WalletState']

export const WALLET_FROZEN_STATE = {
  ...WALLET_STATE,
  status: 'frozen',
  status_changed_by: ADA,
  status_changed_at: '2026-10-04T10:01:00Z',
  status_reason: 'Unknown merchant charged twice',
} satisfies S['WalletState']

export const FREEZE_RESULT = {
  before: WALLET_STATE,
  after: WALLET_FROZEN_STATE,
  after_is_current: true,
  exposure_before: EXPOSURE,
  exposure: { ...EXPOSURE, reserved_usd: '0', count: 2, as_of: '2026-10-04T10:01:01Z' },
} satisfies S['WalletControlResult']

export const PURCHASE = {
  id: 'p1',
  reserved_at: '2026-10-02T10:00:00Z',
  resolved_at: '2026-10-02T10:00:05Z',
  funding_user: ADA,
  spent_by: ADA,
  agent: RESEARCH_AGENT,
  mandate_id: 'm1',
  merchant: { id: 'mer1', origin: 'https://api.example.com', display_name: 'Example API' },
  url: 'https://api.example.com/report',
  purpose: 'report',
  amount_usd: '0.50',
  payment_state: 'settled',
  delivery_outcome: 'response_received',
  refusal: null,
  tx_hash: TX,
  network: 'base',
  kind: 'fetch',
  response_size: 1024,
  response_sha256: null,
} satisfies S['FinancePurchaseView']

export const PURCHASE_PAGE = {
  purchases: [PURCHASE],
  next_cursor: null,
  last_page: true,
  total: 1,
  applied_filters: {},
  sort: 'reserved_at',
  order: 'desc',
  timezone: 'UTC',
  as_of: AS_OF,
} satisfies S['FinancePurchasePage']

export const PURCHASE_DETAIL = {
  ...PURCHASE,
  expected_deliverable: 'A PDF report',
  mandate: {
    id: 'm1',
    task: 'Market research',
    amount_usd: '5.00',
    period: 'none',
    expires_at: '2026-10-31T00:00:00Z',
    status: 'active',
  },
  timeline: [
    { event: 'reserved', at: '2026-10-02T10:00:00Z', detail: null },
    { event: 'signed', at: null, detail: null },
    { event: 'sent', at: '2026-10-02T10:00:01Z', detail: '1 attempt(s)' },
    { event: 'settled', at: '2026-10-02T10:00:05Z', detail: null },
  ],
  settlement: {
    tx_hash: TX,
    block_number: 123450,
    block_time: '2026-10-02T10:00:05Z',
    explorer_url: `https://basescan.org/tx/${TX}`,
  },
  delivery: {
    outcome: 'response_received',
    response_status: 200,
    body_retained: true,
    body_bytes: 2048,
    truncated: false,
  },
  technical: {
    session_id: null,
    turn_id: null,
    method: 'GET',
    request_sha256: 'a'.repeat(64),
    response_sha256: 'c'.repeat(64),
    nonce: '0x' + 'd'.repeat(64),
    valid_before: '2026-10-02T10:05:00Z',
    send_attempts: 1,
  },
} satisfies S['FinancePurchaseDetail']

export const MERCHANT = {
  id: 'mer1',
  origin: 'https://api.example.com',
  pay_to: '0x00000000000000000000000000000000000000c3',
  network: 'base-sepolia',
  display_name: 'Example API',
  status: 'observed',
  status_reason: null,
  status_changed_by: null,
  status_changed_at: null,
  daily_usd: null,
  monthly_usd: null,
  published_max_usd: '1.00',
  first_seen_agent_id: 'agent-research',
  first_seen_agent: RESEARCH_AGENT,
  purchase_count: 4,
  settled_count: 3,
  spent_today_usd: '0.50',
  spent_month_usd: '2.00',
  pending_usd: '0',
  created_at: '2026-10-01T00:00:00Z',
  updated_at: '2026-10-01T00:00:00Z',
} satisfies S['MerchantView']

export const MERCHANTS = [MERCHANT] satisfies S['MerchantView'][]

export const ALLOWANCE = {
  user: ADA,
  daily_usd: '5.00',
  monthly_usd: '50.00',
  frozen: false,
  frozen_reason: null,
  frozen_by: null,
  frozen_at: null,
  set_by: GRACE,
  updated_at: '2026-10-01T00:00:00Z',
  used_today_usd: '0.50',
  pending_today_usd: '0.25',
  used_month_usd: '4.00',
  pending_month_usd: '0.25',
  period_basis: 'reservation_date',
  timezone: 'UTC',
} satisfies S['AllowanceView']

export const ALLOWANCES = [ALLOWANCE] satisfies S['AllowanceView'][]

export const MANDATE = {
  id: 'm1',
  funding_user: ADA,
  agent: RESEARCH_AGENT,
  task: 'Market research',
  amount_usd: '5.00',
  per_purchase_cap_usd: '1.00',
  period: 'monthly',
  usage_window: { kind: 'monthly', start: '2026-10-01T00:00:00Z', end: '2026-11-01T00:00:00Z' },
  settled_usd: '2.00',
  pending_usd: '0.25',
  mandate_remaining_usd: '2.75',
  effective_limits: {
    allowance_remaining_today_usd: '4.25',
    allowance_remaining_month_usd: '45.75',
    allowance_frozen: false,
    per_purchase_cap_usd: '1.00',
    wallet_max_purchase_usd: '5',
    merchant_limits_apply: true,
    wallet_available_usd: '120.25',
    wallet_status: 'active',
  },
  status: 'active',
  created_at: '2026-10-01T08:00:00Z',
  expires_at: '2026-10-31T00:00:00Z',
  revoked_by: null,
  revoked_at: null,
  revoke_reason: null,
  session_id: null,
  spenders: [],
  authorization_ceiling_seconds: 900,
  authorization_ceiling_error: null,
} satisfies S['FinanceMandateView']

export const MANDATES = {
  mandates: [MANDATE],
  next_cursor: null,
  last_page: true,
  total: 1,
  as_of: AS_OF,
} satisfies S['FinanceMandatePage']

export const NOTICES = {
  notices: [
    {
      id: 'n1',
      kind: 'low_balance',
      severity: 'warning',
      incident_key: 'low_balance:wallet:w1',
      title: 'Older notice',
      message: 'Balance dropped.',
      related: null,
      created_at: '2026-10-01T08:00:00Z',
      delivered_at: null,
      status: 'open',
      acknowledged_by: null,
      acknowledged_at: null,
      resolved_by: null,
      resolved_at: null,
      resolution_note: null,
      workflow: 'condition',
      resolved_automatically: false,
    },
    {
      id: 'n2',
      kind: 'scan_halted',
      severity: 'urgent',
      incident_key: 'reconciliation_halted:wallet:w1',
      title: 'Newer notice',
      message: 'Reconciliation halted.',
      related: { type: 'purchase', id: 'p1', href: '/wallet/purchases/p1' },
      created_at: '2026-10-02T08:00:00Z',
      delivered_at: '2026-10-02T08:01:00Z',
      status: 'open',
      acknowledged_by: null,
      acknowledged_at: null,
      resolved_by: null,
      resolved_at: null,
      resolution_note: null,
      workflow: 'condition',
      resolved_automatically: false,
    },
  ],
  can_manage_notices: true,
} satisfies S['WalletNotices']

export const RECONCILIATION = {
  asset: 'USDC',
  network: 'base-sepolia',
  period: {
    since: '2026-10-01T00:00:00Z',
    until: '2026-11-01T00:00:00Z',
    timezone: 'UTC',
    basis: 'chain_date',
    as_of: AS_OF,
    complete: false,
    reconciled_through: AS_OF,
    opening_usd: '60.00',
    opening_unknown_reason: null,
    deposits_usd: '100.00',
    deposit_count: 1,
    settled_outflows_usd: '37.50',
    settled_count: 12,
    unexplained_outflows_usd: '0',
    unexplained_count: 0,
    adjustments_usd: '0',
    closing_ledger_usd: '122.50',
    closing_unknown_reason: null,
    recorded_basis_entries: 0,
    bridge: {
      reserved_in_period_settled_usd: '37.00',
      settled_in_period_usd: '37.50',
      reserved_before_settled_in_usd: '0.50',
      reserved_in_settled_after_usd: '0',
      reserved_in_still_pending_usd: '2.25',
    },
  },
  current: {
    as_of: AS_OF,
    ledger_balance_usd: '122.50',
    ledger_unknown_reason: null,
    pending_usd: '2.25',
    pending_count: 3,
    signed_pending_usd: '1.50',
    signed_count: 2,
    available_usd: '120.25',
    chain_balance_usd: '125.50',
    chain_observed_at: AS_OF,
    chain_error: null,
    unreconciled_difference_usd: '3.00',
    unreconciled_difference_unknown_reason: null,
    reconciled_through_block: 123456,
    scan_checked_at: AS_OF,
    reconciliation_status: 'current',
    halted_reason: null,
    checked_through: AS_OF,
    scan_failure: null,
    scan_failure_detail: null,
    scan_failed_at: null,
  },
} satisfies S['WalletReconciliation']

export const LEDGER_PAGE = {
  entries: [
    {
      id: 'j2',
      occurred_at: '2026-10-02T10:00:05Z',
      recorded_at: '2026-10-02T10:00:30Z',
      time_basis: 'chain',
      kind: 'purchase',
      amount_usd: '-0.50',
      purchase_id: 'p1',
      tx_hash: TX,
      explorer_url: `https://sepolia.basescan.org/tx/${TX}`,
    },
    {
      id: 'j1',
      occurred_at: '2026-10-01T12:00:00Z',
      recorded_at: '2026-10-01T12:00:00Z',
      time_basis: 'recorded',
      kind: 'topup',
      amount_usd: '100.00',
      purchase_id: null,
      tx_hash: null,
      explorer_url: null,
    },
  ],
  next_cursor: null,
  last_page: true,
  total: 2,
  applied_filters: {},
  timezone: 'UTC',
  as_of: AS_OF,
} satisfies S['LedgerPage']

export const PEOPLE = [ADA, GRACE] satisfies S['PersonRef'][]

export const FUNDING_USERS = [ADA, DELETED_USER] satisfies S['PersonRef'][]
