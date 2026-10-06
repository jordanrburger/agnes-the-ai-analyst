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
