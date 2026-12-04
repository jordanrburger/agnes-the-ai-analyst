import { currentBrand } from '../../../brand'
import type { LedgerKind, ReconciliationNow } from '../api/reconciliation'
import { readableCode } from '../format'
import { money } from '../ui'

export const KIND_TEXT: Record<LedgerKind, string> = {
  topup: 'Deposit',
  purchase: 'Settled purchase',
  outflow_unexplained: 'Unexplained outflow',
}

export const STATUS_TEXT: Record<ReconciliationNow['reconciliation_status'], string> = {
  current: 'Current',
  delayed: 'Delayed',
  halted: 'Halted',
}

const REASON_TEXT: Record<string, string> = {
  no_journal_entries: 'no ledger entries yet',
  rpc_mismatch: 'RPC mismatch',
}

export function reasonText(reason: string): string {
  return REASON_TEXT[reason] ?? readableCode(reason)
}

export function unknownText(reason: string | null | undefined): string {
  return reason ? `Unknown (${reasonText(reason)})` : 'Unknown'
}

export function amountOrUnknown(usd: string | null, reason: string | null | undefined): string {
  return usd === null ? unknownText(reason) : money(usd)
}

export function countText(count: number, noun: string, plural = `${noun}s`): string {
  return count === 1 ? `1 ${noun}` : `${count} ${plural}`
}

const SCAN_FAILURE_OTHER = 'the reconciliation job failed with an internal error'

const scanFailureTexts = (brand: string): Record<string, string> => ({
  provider_refused_range: `the blockchain data provider refuses ${brand}'s queries as too large`,
  provider_capacity_insufficient: `the blockchain data provider accepts queries too small for ${brand} to catch up`,
  provider_unavailable: `the blockchain data provider is not answering ${brand}'s requests`,
  provider_rate_limited: `the blockchain data provider is limiting ${brand}'s requests; ${brand} retries automatically`,
  not_configured: 'no blockchain data provider is configured for this network',
  other: SCAN_FAILURE_OTHER,
})

export function scanFailureText(failure: string): string {
  return scanFailureTexts(currentBrand().full)[failure] ?? SCAN_FAILURE_OTHER
}
