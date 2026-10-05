import { ApiError } from '../../api/errors'

const EXPLORERS: Record<string, string> = {
  base: 'https://basescan.org',
  'base-sepolia': 'https://sepolia.basescan.org',
}

const CODE_TEXT: Record<string, string> = {
  wallet_not_provisioned: 'No Agent Wallet is provisioned on this instance',
  wallet_not_active: 'The wallet is not active',
  wallet_not_frozen: 'The wallet is not frozen',
  wallet_not_found: 'That wallet does not exist',
  scan_not_halted: 'Reconciliation is not halted',
  reason_required: 'A reason is required to block a merchant',
  amounts_required: 'Daily and monthly ceilings are required to promote a merchant',
  invalid_amount: 'The amount is not valid',
  merchant_not_found: 'That merchant does not exist',
  user_not_found: 'That user does not exist',
  chain_unavailable: 'chain unavailable',
  chain_mismatch: 'chain mismatch',
  not_configured: 'wallet not configured',
  finance_can_only_narrow: 'Finance can only narrow who may call an access, never widen it',
  renewal_in_flight: 'A renewal of this access is in progress; try again shortly',
  access_revoked: 'This access is revoked',
  reprovision_failed: 'Reprovisioning failed at the merchant',
  allowance_changed:
    'Someone changed this allowance since you opened it; reopen it to see the current values',
  allowance_not_found: 'This person has no Spending Allowance',
  control_audit_failed: 'The change was not made because its audit record could not be written',
}

export function readableCode(code: string): string {
  const known = CODE_TEXT[code]
  if (known) return known
  const words = code.replace(/_/g, ' ')
  return words.charAt(0).toUpperCase() + words.slice(1)
}

function refusal(code: string, message: unknown): string {
  const detail = typeof message === 'string' && message && message !== code ? `: ${message}` : ''
  return `${readableCode(code)}${detail} (${code})`
}

export function refusalText(body: unknown, status: number): string {
  if (body && typeof body === 'object') {
    const record = body as Record<string, unknown>
    const detail = record.detail
    if (detail && typeof detail === 'object' && !Array.isArray(detail)) {
      const d = detail as Record<string, unknown>
      if (typeof d.code === 'string') return refusal(d.code, d.message)
      if (typeof d.error === 'string') return refusal(d.error, d.message)
    }
    if (typeof record.error === 'string') return refusal(record.error, record.message)
    if (typeof detail === 'string') return detail
    if (Array.isArray(detail)) {
      const messages = detail.flatMap((item) =>
        item && typeof item === 'object' && typeof (item as { msg?: unknown }).msg === 'string'
          ? [(item as { msg: string }).msg]
          : [],
      )
      if (messages.length > 0) return messages.join('; ')
    }
  }
  return `HTTP ${status}`
}

export function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

export function isNotFound(error: unknown): boolean {
  return error instanceof ApiError && error.status === 404
}

export function explorerUrl(
  network: string | undefined,
  kind: 'address' | 'tx',
  value: string,
): string | null {
  const base = network ? EXPLORERS[network] : undefined
  return base ? `${base}/${kind}/${value}` : null
}

export function usd(value: string | null | undefined): string {
  return value === null || value === undefined || value === '' ? '—' : `$${value}`
}

export function when(iso: string | null | undefined): string {
  if (!iso) return '—'
  const date = new Date(iso)
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString()
}

export function shortHash(hash: string): string {
  return hash.length > 14 ? `${hash.slice(0, 8)}…${hash.slice(-4)}` : hash
}

export function balanceText(balance: string | null, error: string | null | undefined): string {
  if (balance !== null) return usd(balance)
  return error ? `Unknown (${readableCode(error)})` : 'Unknown'
}
