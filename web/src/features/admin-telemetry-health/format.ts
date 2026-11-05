import { formatNumber, formatPercent } from '../../patterns/numberFormat'

export function percent(share: number): string {
  return formatPercent(share, { digits: share < 0.1 && share > 0 ? 1 : 0, fixed: true })
}

export function duration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return '—'
  return ms >= 1000
    ? `${formatNumber(ms / 1000, { digits: ms >= 10_000 ? 0 : 1, fixed: true })} s`
    : `${ms} ms`
}

export function seconds(value: number): string {
  if (value < 60) return `${value} s`
  const minutes = Math.floor(value / 60)
  return minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${minutes % 60} min`
}

export const OUTCOME_WORDS: Record<string, string> = {
  accepted: 'Accepted',
  busy: 'Refused, every slot busy',
  db_unavailable: 'Refused, database did not answer',
  inbox_full: 'Refused, inbox full',
  client_gone_stored: 'Client left, batch stored',
  client_gone_lost: 'Client left, batch not confirmed',
  too_large: 'Refused, batch too large',
  undecodable: 'Refused, batch could not be decoded',
  unauthorized: 'Turned away, token refused',
  unknown_signal: 'Unknown signal',
  unsupported_media_type: 'Not an OTLP protobuf request',
  failed: 'Failed',
}
