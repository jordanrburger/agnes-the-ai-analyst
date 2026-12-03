import type { components } from '../../api/schema'

export type Mandate = components['schemas']['MandateView']
export type MandateCreate = components['schemas']['MandateCreateBody']
export type MandateUpdate = components['schemas']['MandateUpdateBody']
export type SpenderRef = components['schemas']['SpenderRef']
export type Funding = components['schemas']['WalletFundingView']
export type Purchase = components['schemas']['HistoryPurchase']
export type WalletSpending = components['schemas']['WalletSpending']
export type ShareTarget = components['schemas']['ShareTargetResponse']

export const TASK_EXAMPLE =
  'Buy hourly weather data for Prague from weather.example to feed the flood-risk dashboard'

export const SPENDING_MESSAGES: Record<string, string> = {
  standing_mandate_exists:
    'This agent already has a standing budget. Revoke it first to set a new one.',
  allowance_missing: 'You have no spending allowance yet. Ask your wallet admin to set one.',
  allowance_frozen: 'Your spending allowance is frozen.',
  wallet_frozen: 'The company wallet is frozen.',
  wallet_not_provisioned: 'The company wallet is not set up yet.',
  wallet_disabled: 'Agent spending is switched off on this instance.',
  invalid_amount: 'Enter a valid USD amount; the per-purchase cap cannot exceed the budget.',
  invalid_period: 'Choose one-off or monthly.',
  task_required: 'Describe what the budget is for.',
  task_is_placeholder: `That is interface text, not a task. Say what is bought and from whom or why, for example: ${TASK_EXAMPLE}`,
  task_too_long: 'The task is too long. Keep it under 2000 characters.',
  mandate_revision_conflict: 'This budget changed while you were editing; review and save again.',
  purchase_in_flight: 'A purchase is in progress; try again in a moment.',
  spenders_owner_only: "Only the agent's owner can choose who spends from this budget.",
  too_many_spenders: 'A budget can be shared with at most 50 people and groups.',
  spender_cannot_run_agent:
    'That person or group cannot run this agent, so they cannot spend for it.',
  spender_not_found: 'No account matches that email.',
  spender_group_not_found: 'That group no longer exists.',
  amount_below_usage:
    'The budget cannot be set below what has already been spent or is on its way to being paid.',
  no_changes: 'Nothing differs from the current budget.',
  expires_in_the_past: 'Pick an expiry date in the future.',
  agent_not_runnable: 'You cannot run this agent, so you cannot fund it.',
  chat_access_denied: 'You do not have chat access, so you cannot fund an agent.',
  mandate_not_found: 'That budget no longer exists.',
  mandate_not_active: 'That budget is no longer active.',
  not_mandate_owner: 'Only the person who set this budget can revoke it.',
  agent_not_selected_mode:
    'This agent can reach everything you can, so it cannot get an agent token. Only an agent with its own scope can.',
  invalid_name: 'Give the token a name.',
  invalid_expiry: 'Choose an expiry between 1 day and 10 years.',
  agent_not_owned: "Only the agent's owner can create its tokens.",
  agent_not_found: 'This agent no longer exists.',
}

const message = (code: string): string => SPENDING_MESSAGES[code] ?? ''

export const parseUsd = (raw: string): string | null => {
  const value = raw.trim()
  return /^\d+(\.\d{1,6})?$/.test(value) ? value : null
}

export const isoDay = (now: number, offsetDays: number): string => {
  const d = new Date(now)
  d.setUTCDate(d.getUTCDate() + offsetDays)
  return d.toISOString().slice(0, 10)
}

export interface BudgetForm {
  amount: string
  period: 'none' | 'monthly'
  expires: string
  cap: string
  task: string
}

export interface EditForm {
  amount: string
  cap: string
  expires: string
  task: string
}

type Checked = { amount: string; cap: string | null; error?: never } | { error: string }

function check(form: Pick<EditForm, 'amount' | 'cap' | 'task' | 'expires'>): Checked {
  const amount = parseUsd(form.amount)
  const cap = form.cap.trim() ? parseUsd(form.cap) : null
  if (!amount || Number(amount) <= 0) return { error: message('invalid_amount') }
  if (form.cap.trim() && !cap) return { error: message('invalid_amount') }
  if (!form.task.trim()) return { error: message('task_required') }
  if (!form.expires) return { error: message('expires_in_the_past') }
  return { amount, cap }
}

const endOfDay = (day: string): string => `${day}T23:59:59Z`

export function createRequest(
  form: BudgetForm,
  agentId: string,
): { body: MandateCreate; error?: never } | { error: string; body?: never } {
  const checked = check(form)
  if (checked.error !== undefined) return { error: checked.error }
  return {
    body: {
      agent_id: agentId,
      session_id: null,
      amount_usd: checked.amount,
      period: form.period,
      task: form.task.trim(),
      expires_at: endOfDay(form.expires),
      ...(checked.cap ? { per_purchase_cap_usd: checked.cap } : {}),
    },
  }
}

export function updateRequest(
  form: EditForm,
  mandate: Mandate,
): { body: MandateUpdate; error?: never } | { error: string; body?: never } {
  const checked = check(form)
  if (checked.error !== undefined) return { error: checked.error }
  const body: MandateUpdate = { expected_revision: mandate.revision }
  if (form.task.trim() !== mandate.task) body.task = form.task.trim()
  if (checked.amount !== mandate.amount_usd) body.amount_usd = checked.amount
  if (checked.cap !== (mandate.per_purchase_cap_usd || null))
    body.per_purchase_cap_usd = checked.cap
  if (form.expires !== mandate.expires_at.slice(0, 10)) body.expires_at = endOfDay(form.expires)
  if (Object.keys(body).length === 1) return { error: message('no_changes') }
  return { body }
}

export const TOKEN_DAYS = [
  { value: '30', label: '30 days' },
  { value: '90', label: '90 days' },
  { value: '365', label: '1 year' },
]

export interface IssuedToken {
  token: string
  expiresAt: string | null
}

export function parseIssued(raw: unknown): IssuedToken | null {
  if (!raw || typeof raw !== 'object' || !('token' in raw) || typeof raw.token !== 'string')
    return null
  const expires = 'expires_at' in raw && typeof raw.expires_at === 'string' ? raw.expires_at : null
  return { token: raw.token, expiresAt: expires }
}
