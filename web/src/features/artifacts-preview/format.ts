import type { AccessLabel } from './types'

const ACCESS_COPY: Record<AccessLabel, string> = {
  only_owner: 'Only owner',
  selected: 'Selected people',
  everyone: 'Everyone',
  public: 'Public link',
}

export function accessCopy(label: AccessLabel | null | undefined, mine: boolean): string {
  if (!label) return '—'
  if (label === 'only_owner' && mine) return 'Only me'
  return ACCESS_COPY[label]
}

export function editedText(iso: string | null | undefined, now: Date = new Date()): string {
  if (!iso) return '—'
  const then = new Date(iso)
  if (Number.isNaN(then.getTime())) return '—'
  const minutes = Math.round((now.getTime() - then.getTime()) / 60000)
  if (minutes < 1) return 'just now'
  if (minutes < 60) return `${minutes} min ago`
  const hours = Math.round(minutes / 60)
  if (hours < 24) return `${hours} h ago`
  const days = Math.round(hours / 24)
  if (days < 30) return `${days} d ago`
  return then.toISOString().slice(0, 10)
}

export function plural(count: number, noun: string): string {
  return `${count} ${noun}${count === 1 ? '' : 's'}`
}
