import { StatusMark } from '../../../patterns/StatusMark'
import { sentenceWord, type StatusTone } from '../../../patterns/statusWords'

const STATE_TONE: Record<string, StatusTone> = {
  active: 'ready',
  settled: 'ready',
  resolved: 'ready',
  current: 'ready',
  frozen: 'paused',
  reserved: 'draft',
  signed: 'draft',
  observed: 'draft',
  promoted: 'ready',
  acknowledged: 'draft',
  provisioning: 'running',
  open: 'needs-you',
  delayed: 'stuck',
  refused: 'failed',
  blocked: 'failed',
  provisioning_failed: 'failed',
  failed: 'failed',
  halted: 'failed',
  released: 'stopped',
  expired: 'stopped',
  revoked: 'stopped',
  deleted: 'unavailable',
}

export function walletStatus(
  value: string,
  label: string = sentenceWord(value),
): { tone: StatusTone; label: string } {
  return { tone: STATE_TONE[value] ?? 'draft', label }
}

export function WalletStatus({ value, label }: { value: string; label?: string }) {
  return <StatusMark {...walletStatus(value, label)} />
}

export const MUTED = 'tw:text-muted-foreground'

export function Dash() {
  return <span className={MUTED}>—</span>
}
