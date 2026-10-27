export const count = new Intl.NumberFormat()

export function percent(share: number): string {
  const value = share * 100
  return `${value < 10 && value > 0 ? value.toFixed(1) : Math.round(value)} %`
}

export function duration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return '—'
  return ms >= 1000 ? `${(ms / 1000).toFixed(ms >= 10_000 ? 0 : 1)} s` : `${ms} ms`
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
  client_gone_stored: 'Client left, batch stored',
  client_gone_lost: 'Client left, batch not confirmed',
  too_large: 'Refused, batch too large',
  undecodable: 'Refused, batch could not be decoded',
  unauthorized: 'Turned away, token refused',
  unknown_signal: 'Unknown signal',
  unsupported_media_type: 'Not an OTLP protobuf request',
  processed: 'Processed',
  failed: 'Failed',
}

export function plural(value: number, noun: string): string {
  return `${count.format(value)} ${value === 1 ? noun : `${noun}s`}`
}
